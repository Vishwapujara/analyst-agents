# Phase 4 Part A: the serverless pipeline.
#
#   POST /runs ─► API Gateway (API key + usage plan) ─► api Lambda ─► runs table: queued
#                                                          │
#                                                          ▼
#                                    SQS queue ──(3 failed receives)──► dead-letter queue
#                                                          │
#                                                          ▼
#                              orchestrator Lambda (at most 2 at once: Groq's free tier)
#                                runs the Phase 2 pipeline, report ─► S3 reports/<run_id>/
#   GET /runs/{id} ─► api Lambda ─► status + a presigned report link
#
# Both functions run the same container image (services/Dockerfile) with a
# different handler. The image is built and pushed by infra/scripts/deploy.sh.

variable "env" {
  type = string
}

variable "region" {
  type = string
}

variable "image_tag" {
  type        = string
  description = "The image to run (written to image_tag.auto.tfvars by infra/scripts/deploy.sh)"
}

variable "runs_table_name" {
  type = string
}

variable "data_bucket" {
  type = string
}

variable "reports_bucket" {
  type = string
}

variable "api_role_arn" {
  type = string
}

variable "orchestrator_role_arn" {
  type = string
}

variable "sweeper_role_arn" {
  type = string
}

variable "force_destroy" {
  type    = bool
  default = false
}

variable "sandbox_function" {
  type        = string
  default     = ""
  description = "Phase 5: the sandbox function the orchestrator sends code to; empty = run code in the orchestrator"
}

variable "model_profile" {
  type        = string
  default     = "cloud"
  description = "config/models.yaml profile: cloud = Groq's free tier; eval = the same model on OpenRouter (paid, no daily request cap)"
}

variable "web" {
  type        = bool
  default     = false
  description = "Phase 9: add the web app's /web routes (count can't depend on the pool's ARN: unknown until apply)"
}

variable "user_pool_arn" {
  type        = string
  default     = ""
  description = "Phase 9: the Cognito user pool whose tokens the /web routes accept"
}

variable "site_origin" {
  type        = string
  default     = ""
  description = "Phase 9: the web app's origin (https://<cloudfront domain>), the only one the browser may call the API from"
}

variable "web_daily_limit" {
  type        = number
  default     = 3
  description = "Phase 9: new questions (ones that reach the model) each web user may ask per day (UTC); admins are exempt"
}

variable "web_site_daily_limit" {
  type        = number
  default     = 15
  description = "Phase 9: new questions all web users together may ask per day (UTC). Groq's free tier allows 100 model requests a day across dev and prod, a question uses ~3-7, and the deploy's canary and gate need some"
}

variable "nightly_eval" {
  type        = bool
  default     = false
  description = "Phase 6: run the smoke evaluation every night (count can't depend on a role ARN: unknown until apply)"
}

variable "evaluator_role_arn" {
  type    = string
  default = ""
}

variable "spans_log_group" {
  type        = string
  default     = ""
  description = "Phase 6: the log group X-Ray stores spans in; empty = spans aren't exported"
}

variable "mcp_urls" {
  type        = map(string)
  default     = {}
  description = "Phase 5: catalog and storage MCP server URLs; empty = in-process calls"
}

variable "chaos_enabled" {
  type        = bool
  default     = false
  description = "dev only: lets test messages crash a worker on purpose (the break-it tests, 4.11)"
}

locals {
  prefix = "analyst-agents-${var.env}"
  # The orchestrator may run up to 12 min (runs are capped at 10 by the run limits, 2.8).
  # Lambda requires the queue's visibility timeout to be at least the function's timeout,
  # or a message would reappear while its first worker is still on it (4.11c).
  orchestrator_timeout_s = 720
  visibility_timeout_s   = 900
}

# --- The image registry -------------------------------------------------------
resource "aws_ecr_repository" "this" {
  name                 = local.prefix
  image_tag_mutability = "IMMUTABLE" # a tag always means the same image: rollbacks are exact
  force_delete         = var.force_destroy
  image_scanning_configuration {
    scan_on_push = true # known vulnerabilities in the image's packages
  }
}

resource "aws_ecr_lifecycle_policy" "this" {
  repository = aws_ecr_repository.this.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep the last 5 images (storage costs money)"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 5 }
      action       = { type = "expire" }
    }]
  })
}

# --- The queue ------------------------------------------------------------------
resource "aws_sqs_queue" "dlq" {
  name                      = "${local.prefix}-runs-dlq"
  message_retention_seconds = 1209600 # 14 days to inspect and redrive
  sqs_managed_sse_enabled   = true
}

resource "aws_sqs_queue" "runs" {
  name                       = "${local.prefix}-runs"
  visibility_timeout_seconds = local.visibility_timeout_s
  message_retention_seconds  = 345600 # 4 days
  sqs_managed_sse_enabled    = true
  redrive_policy = jsonencode({
    deadLetterTargetArn = aws_sqs_queue.dlq.arn
    maxReceiveCount     = 3 # a poison message stops after 3 tries (4.1)
  })
}

resource "aws_sqs_queue_redrive_allow_policy" "dlq" {
  queue_url = aws_sqs_queue.dlq.id
  redrive_allow_policy = jsonencode({
    redrivePermission = "byQueue"
    sourceQueueArns   = [aws_sqs_queue.runs.arn]
  })
}

# --- Logs: created here so they get a retention period (the default keeps them forever)
resource "aws_cloudwatch_log_group" "fn" {
  for_each          = toset(["api", "orchestrator", "sweeper"])
  name              = "/aws/lambda/${local.prefix}-${each.key}"
  retention_in_days = 14
}

# --- The functions ---------------------------------------------------------------
resource "aws_lambda_function" "api" {
  function_name = "${local.prefix}-api"
  role          = var.api_role_arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.this.repository_url}:${var.image_tag}"
  architectures = ["arm64"]
  memory_size   = 1024
  timeout       = 29 # API Gateway waits at most 29 s
  image_config {
    command = ["services.api.handler.handler"]
  }
  environment {
    variables = {
      ENV            = var.env
      RUNS_TABLE     = var.runs_table_name
      QUEUE_URL      = aws_sqs_queue.runs.url
      REPORTS_BUCKET = var.reports_bucket
      DATA_VERSION   = "v1" # part of the cache key (4.9)
      MPLCONFIGDIR   = "/tmp/mpl"
      # Phase 9, the web app
      ALLOWED_ORIGIN       = var.site_origin
      WEB_DAILY_LIMIT      = tostring(var.web_daily_limit)
      WEB_SITE_DAILY_LIMIT = tostring(var.web_site_daily_limit)
      DASHBOARD            = local.prefix
      SPANS_LOG_GROUP      = var.spans_log_group
    }
  }
  depends_on = [aws_cloudwatch_log_group.fn]
}

resource "aws_lambda_function" "orchestrator" {
  function_name = "${local.prefix}-orchestrator"
  role          = var.orchestrator_role_arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.this.repository_url}:${var.image_tag}"
  architectures = ["arm64"]
  memory_size   = 2048
  timeout       = local.orchestrator_timeout_s
  ephemeral_storage {
    size = 1024 # /tmp: the tables (~31 MB) and the sandbox's working folders
  }
  image_config {
    command = ["services.orchestrator.handler.handler"]
  }
  environment {
    variables = {
      ENV              = var.env
      RUNS_TABLE       = var.runs_table_name
      DATA_BUCKET      = var.data_bucket
      DATA_VERSION     = "v1"
      ANALYST_DATA_DIR = "/tmp/data/parquet"
      REPORTS_BUCKET   = var.reports_bucket
      MODEL_PROFILE    = var.model_profile
      MPLCONFIGDIR     = "/tmp/mpl"
      QUEUE_URL        = aws_sqs_queue.runs.url # to delay a retried message (4.6b)
      CHAOS_ENABLED    = var.chaos_enabled ? "1" : "0"
      SANDBOX_FUNCTION = var.sandbox_function
      SPANS_LOG_GROUP  = var.spans_log_group
      CATALOG_URL      = lookup(var.mcp_urls, "catalog", "")
      STORAGE_URL      = lookup(var.mcp_urls, "storage", "")
    }
  }
  publish    = true # 7.6: every change is a numbered version; the "live" alias says which one runs
  depends_on = [aws_cloudwatch_log_group.fn]
}

# --- 7.6: gradual rollout ---------------------------------------------------------------
# The queue triggers the alias, not the function. infra/scripts/canary.py moves the
# alias from the old version to the new one: 10% of runs for 5 minutes (alias
# weights), then all of them, or back to the old version if the canary alarm fires.
# (CodeDeploy does the same with the same alias weights, but AWS's free plan doesn't
# include it: SubscriptionRequiredException.) Terraform creates the alias once and
# then leaves its version to the canary script (ignore_changes).
resource "aws_lambda_alias" "live" {
  name             = "live"
  function_name    = aws_lambda_function.orchestrator.function_name
  function_version = aws_lambda_function.orchestrator.version
  lifecycle {
    ignore_changes = [function_version, routing_config]
  }
}

# The canary's alarm: errors through the alias, 2 or more in a minute. Not the
# 5-minute orchestrator-errors alarm (monitoring module): too slow for a 5-minute canary.
# It has no actions: the canary script reads it.
resource "aws_cloudwatch_metric_alarm" "canary" {
  alarm_name          = "${local.prefix}-orchestrator-canary-errors"
  alarm_description   = "Errors through the live alias during a release: infra/scripts/canary.py rolls back."
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.orchestrator.function_name, Resource = "${aws_lambda_function.orchestrator.function_name}:live" }
  statistic           = "Sum"
  threshold           = 2
  comparison_operator = "GreaterThanOrEqualToThreshold"
  period              = 60
  evaluation_periods  = 1
  treat_missing_data  = "notBreaching"
}

resource "aws_lambda_event_source_mapping" "runs" {
  event_source_arn = aws_sqs_queue.runs.arn
  function_name    = aws_lambda_alias.live.arn
  batch_size       = 1 # one run per invocation
  scaling_config {
    maximum_concurrency = 2 # the lowest allowed: Groq's free tier allows ~8K tokens a minute
  }
}

# --- The sweeper (4.6d): every minute, requeue runs whose worker stopped responding
resource "aws_lambda_function" "sweeper" {
  function_name = "${local.prefix}-sweeper"
  role          = var.sweeper_role_arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.this.repository_url}:${var.image_tag}"
  architectures = ["arm64"]
  memory_size   = 256
  timeout       = 60
  image_config {
    command = ["services.sweeper.handler.handler"]
  }
  environment {
    variables = {
      ENV        = var.env
      RUNS_TABLE = var.runs_table_name
      QUEUE_URL  = aws_sqs_queue.runs.url
    }
  }
  depends_on = [aws_cloudwatch_log_group.fn]
}

resource "aws_cloudwatch_event_rule" "sweep" {
  name                = "${local.prefix}-sweep"
  description         = "Requeue runs whose lease expired (crashed workers)"
  schedule_expression = "rate(1 minute)"
}

resource "aws_cloudwatch_event_target" "sweep" {
  rule = aws_cloudwatch_event_rule.sweep.name
  arn  = aws_lambda_function.sweeper.arn
}

resource "aws_lambda_permission" "sweep" {
  statement_id  = "AllowEventBridge"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.sweeper.function_name
  principal     = "events.amazonaws.com"
  source_arn    = aws_cloudwatch_event_rule.sweep.arn
}

# --- The API ---------------------------------------------------------------------
resource "aws_api_gateway_rest_api" "this" {
  name = "${local.prefix}-api"
  endpoint_configuration {
    types = ["REGIONAL"]
  }
}

resource "aws_api_gateway_resource" "runs" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_rest_api.this.root_resource_id
  path_part   = "runs"
}

resource "aws_api_gateway_resource" "run" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_resource.runs.id
  path_part   = "{id}"
}

locals {
  routes = {
    submit = { resource_id = aws_api_gateway_resource.runs.id, method = "POST" }
    status = { resource_id = aws_api_gateway_resource.run.id, method = "GET" }
  }
}

resource "aws_api_gateway_method" "this" {
  for_each         = local.routes
  rest_api_id      = aws_api_gateway_rest_api.this.id
  resource_id      = each.value.resource_id
  http_method      = each.value.method
  authorization    = "NONE"
  api_key_required = true # no key, no access (4.10)
}

resource "aws_api_gateway_integration" "this" {
  for_each                = local.routes
  rest_api_id             = aws_api_gateway_rest_api.this.id
  resource_id             = each.value.resource_id
  http_method             = aws_api_gateway_method.this[each.key].http_method
  integration_http_method = "POST" # Lambda is always invoked with POST
  type                    = "AWS_PROXY"
  uri                     = aws_lambda_function.api.invoke_arn
}

# --- Phase 9: the web app's routes, /web/{proxy+} -------------------------------
# Signed-in users only: API Gateway checks the Cognito ID token before the function
# runs. No API key here (a browser can't keep one); each user's daily limit is
# enforced by the function. The browser's CORS preflight (OPTIONS) carries no
# token, so it gets its own unauthenticated method that only returns headers.
locals {
  web      = var.web
  web_cors = { for k, v in local.cors_headers : "method.response.header.${k}" => "'${v}'" }
  cors_headers = {
    "Access-Control-Allow-Origin"  = var.site_origin
    "Access-Control-Allow-Headers" = "Authorization,Content-Type"
    "Access-Control-Allow-Methods" = "GET,POST,OPTIONS"
    "Access-Control-Max-Age"       = "600"
  }
}

resource "aws_api_gateway_authorizer" "cognito" {
  count         = local.web ? 1 : 0
  name          = "${local.prefix}-cognito"
  rest_api_id   = aws_api_gateway_rest_api.this.id
  type          = "COGNITO_USER_POOLS"
  provider_arns = [var.user_pool_arn]
}

resource "aws_api_gateway_resource" "web" {
  count       = local.web ? 1 : 0
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_rest_api.this.root_resource_id
  path_part   = "web"
}

resource "aws_api_gateway_resource" "web_proxy" {
  count       = local.web ? 1 : 0
  rest_api_id = aws_api_gateway_rest_api.this.id
  parent_id   = aws_api_gateway_resource.web[0].id
  path_part   = "{proxy+}"
}

resource "aws_api_gateway_method" "web" {
  count         = local.web ? 1 : 0
  rest_api_id   = aws_api_gateway_rest_api.this.id
  resource_id   = aws_api_gateway_resource.web_proxy[0].id
  http_method   = "ANY"
  authorization = "COGNITO_USER_POOLS"
  authorizer_id = aws_api_gateway_authorizer.cognito[0].id
}

resource "aws_api_gateway_integration" "web" {
  count                   = local.web ? 1 : 0
  rest_api_id             = aws_api_gateway_rest_api.this.id
  resource_id             = aws_api_gateway_resource.web_proxy[0].id
  http_method             = aws_api_gateway_method.web[0].http_method
  integration_http_method = "POST"
  type                    = "AWS_PROXY"
  uri                     = aws_lambda_function.api.invoke_arn
}

resource "aws_api_gateway_method" "web_options" {
  count         = local.web ? 1 : 0
  rest_api_id   = aws_api_gateway_rest_api.this.id
  resource_id   = aws_api_gateway_resource.web_proxy[0].id
  http_method   = "OPTIONS"
  authorization = "NONE"
}

resource "aws_api_gateway_integration" "web_options" {
  count             = local.web ? 1 : 0
  rest_api_id       = aws_api_gateway_rest_api.this.id
  resource_id       = aws_api_gateway_resource.web_proxy[0].id
  http_method       = aws_api_gateway_method.web_options[0].http_method
  type              = "MOCK"
  request_templates = { "application/json" = jsonencode({ statusCode = 200 }) }
}

resource "aws_api_gateway_method_response" "web_options" {
  count               = local.web ? 1 : 0
  rest_api_id         = aws_api_gateway_rest_api.this.id
  resource_id         = aws_api_gateway_resource.web_proxy[0].id
  http_method         = aws_api_gateway_method.web_options[0].http_method
  status_code         = "200"
  response_parameters = { for k in keys(local.web_cors) : k => true }
}

resource "aws_api_gateway_integration_response" "web_options" {
  count               = local.web ? 1 : 0
  rest_api_id         = aws_api_gateway_rest_api.this.id
  resource_id         = aws_api_gateway_resource.web_proxy[0].id
  http_method         = aws_api_gateway_method.web_options[0].http_method
  status_code         = aws_api_gateway_method_response.web_options[0].status_code
  response_parameters = local.web_cors
  depends_on          = [aws_api_gateway_integration.web_options]
}

# Errors API Gateway itself returns (an expired token: 401; throttled: 429) need
# the CORS headers too, or the browser hides them from the app as "network error".
resource "aws_api_gateway_gateway_response" "cors" {
  for_each      = local.web ? toset(["DEFAULT_4XX", "DEFAULT_5XX"]) : toset([])
  rest_api_id   = aws_api_gateway_rest_api.this.id
  response_type = each.key
  response_parameters = {
    "gatewayresponse.header.Access-Control-Allow-Origin"  = "'${var.site_origin}'"
    "gatewayresponse.header.Access-Control-Allow-Headers" = "'Authorization,Content-Type'"
  }
}

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.this.execution_arn}/*/*"
}

resource "aws_api_gateway_deployment" "this" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  triggers = {
    # A new snapshot whenever the API's definition changes. Hashing the resources themselves
    # broke (Jan 1, 2027): some attributes are filled in during apply, so the hash changed
    # mid-apply ("inconsistent final plan"). The definition is this file plus its inputs.
    redeploy = sha1(join(",", [filesha1("${path.module}/main.tf"), var.site_origin, var.user_pool_arn, tostring(var.web)]))
  }
  # The hash above names no resources, so the order must be stated: a snapshot taken before a
  # route's integration exists is refused ("No integration defined for method"). That broke
  # prod's first web deploy (Jan 1, 2027); dev's routes already existed.
  depends_on = [
    aws_api_gateway_method.this,
    aws_api_gateway_integration.this,
    aws_api_gateway_method.web,
    aws_api_gateway_integration.web,
    aws_api_gateway_method.web_options,
    aws_api_gateway_integration.web_options,
    aws_api_gateway_method_response.web_options,
    aws_api_gateway_integration_response.web_options,
    aws_api_gateway_gateway_response.cors,
  ]
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_api_gateway_stage" "v1" {
  rest_api_id   = aws_api_gateway_rest_api.this.id
  deployment_id = aws_api_gateway_deployment.this.id
  stage_name    = "v1"
}

# A ceiling for every route, the web's included (the key's usage plan is lower still)
resource "aws_api_gateway_method_settings" "all" {
  rest_api_id = aws_api_gateway_rest_api.this.id
  stage_name  = aws_api_gateway_stage.v1.stage_name
  method_path = "*/*"
  settings {
    throttling_rate_limit  = 5
    throttling_burst_limit = 10
  }
}

# The key and its limits. The key's value is generated by AWS and kept in
# Terraform's state (private, encrypted bucket); it only unlocks this
# rate-limited API. Rotate it with: terraform apply -replace=module.pipeline.aws_api_gateway_api_key.owner
resource "aws_api_gateway_api_key" "owner" {
  name = "${local.prefix}-owner"
}

resource "aws_api_gateway_usage_plan" "owner" {
  name = "${local.prefix}-owner"
  api_stages {
    api_id = aws_api_gateway_rest_api.this.id
    stage  = aws_api_gateway_stage.v1.stage_name
  }
  throttle_settings {
    rate_limit  = 2 # requests per second
    burst_limit = 5
  }
  quota_settings {
    limit  = 200 # requests per day
    period = "DAY"
  }
}

resource "aws_api_gateway_usage_plan_key" "owner" {
  key_id        = aws_api_gateway_api_key.owner.id
  key_type      = "API_KEY"
  usage_plan_id = aws_api_gateway_usage_plan.owner.id
}

output "api_url" {
  value = "${aws_api_gateway_stage.v1.invoke_url}/runs"
}

output "api_base_url" {
  value = aws_api_gateway_stage.v1.invoke_url
}

output "api_key_id" {
  value = aws_api_gateway_api_key.owner.id
}

output "ecr_repository_url" {
  value = aws_ecr_repository.this.repository_url
}

output "queue_url" {
  value = aws_sqs_queue.runs.url
}

output "dlq_url" {
  value = aws_sqs_queue.dlq.url
}

output "orchestrator_function" {
  value = aws_lambda_function.orchestrator.function_name
}

output "queue_arn" {
  value = aws_sqs_queue.runs.arn
}

output "dlq_arn" {
  value = aws_sqs_queue.dlq.arn
}

# --- 6.6: the nightly evaluation -----------------------------------------------------
# The 5 smoke questions through the real cloud path every night, judged against the
# gold answers; the accuracy becomes a metric (monitoring module).

resource "aws_cloudwatch_log_group" "evaluator" {
  count             = var.nightly_eval ? 1 : 0
  name              = "/aws/lambda/${local.prefix}-evaluator"
  retention_in_days = 14
}

resource "aws_lambda_function" "evaluator" {
  count         = var.nightly_eval ? 1 : 0
  function_name = "${local.prefix}-evaluator"
  role          = var.evaluator_role_arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.this.repository_url}:${var.image_tag}"
  architectures = ["arm64"]
  memory_size   = 2048
  timeout       = 900 # 5 questions, one after another, ~3-5 min; the most Lambda allows
  ephemeral_storage {
    size = 1024
  }
  image_config {
    command = ["services.evaluator.handler.handler"]
  }
  environment {
    variables = {
      ENV              = var.env
      DATA_BUCKET      = var.data_bucket
      DATA_VERSION     = "v1"
      ANALYST_DATA_DIR = "/tmp/data/parquet"
      MODEL_PROFILE    = var.model_profile
      MPLCONFIGDIR     = "/tmp/mpl"
      SANDBOX_FUNCTION = var.sandbox_function
      CATALOG_URL      = lookup(var.mcp_urls, "catalog", "")
      SPANS_LOG_GROUP  = var.spans_log_group
    }
  }
  depends_on = [aws_cloudwatch_log_group.evaluator]
}

data "aws_iam_policy_document" "scheduler_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  count              = var.nightly_eval ? 1 : 0
  name               = "${local.prefix}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_trust.json
}

resource "aws_iam_role_policy" "scheduler" {
  count = var.nightly_eval ? 1 : 0
  name  = "invoke-evaluator"
  role  = aws_iam_role.scheduler[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction",
    Resource = aws_lambda_function.evaluator[0].arn }]
  })
}

resource "aws_scheduler_schedule" "nightly_eval" {
  count                        = var.nightly_eval ? 1 : 0
  name                         = "${local.prefix}-nightly-eval"
  schedule_expression          = "cron(0 7 * * ? *)" # 07:00 UTC = 2-3 am US Eastern
  schedule_expression_timezone = "UTC"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_lambda_function.evaluator[0].arn
    role_arn = aws_iam_role.scheduler[0].arn
    input    = jsonencode({})
    retry_policy {
      maximum_retry_attempts = 0 # a failed night shows as missing data, not as 3 more runs
    }
  }
}

output "evaluator_function" {
  value = !var.nightly_eval ? null : aws_lambda_function.evaluator[0].function_name
}
