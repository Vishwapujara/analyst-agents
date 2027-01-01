# Step 3.4: one role per component, each with only what it needs (NFR-14),
# plus the slot for the model provider's API key in SSM Parameter Store.
#
#   role          can                                                       can't
#   submit        (the api function) runs table: get, put, update, query its web indexes; send to   data, the key
#                 the queue; read reports/* for links; logs
#   orchestrator  take runs from the queue; runs table: get, put, update; read data; write reports/*; data writes, deletes, other secrets
#                 read its own keys; call the sandbox; logs
#   sandbox       read data; logs; network interfaces       anything else: no writes at all,
#                 for its private subnets (Phase 5)         no table, queue, keys or reports
#   sweeper       query the active_leases index; get, update runs; send to   S3, the key
#                 the queue; logs
#
# Phase 5: the sandbox lost its write to reports/* (it never used it: the orchestrator
# saves reports), so code that reads the role's credentials can only read public data.

variable "env" {
  type = string
}

variable "region" {
  type = string
}

variable "account_id" {
  type = string
}

variable "data_bucket_arn" {
  type = string
}

variable "reports_bucket_arn" {
  type = string
}

variable "runs_table_arn" {
  type = string
}

locals {
  prefix = "analyst-agents-${var.env}"
  # The run queue (Phase 4), by name: the pipeline module creates it and needs these roles
  queue_arn = "arn:aws:sqs:${var.region}:${var.account_id}:analyst-agents-${var.env}-runs"
  # Each Lambda writes logs only to its own log group
  logs = "arn:aws:logs:${var.region}:${var.account_id}:log-group:/aws/lambda/${local.prefix}"
  # Phase 6: spans go to X-Ray's OTLP endpoint, which stores them in this log group
  spans_log = "arn:aws:logs:${var.region}:${var.account_id}:log-group:/analyst-agents/${var.env}/spans:*"
}

# Phase 6: what a function needs to send its spans (6.1)
data "aws_iam_policy_document" "spans" {
  statement {
    sid       = "SendSpans"
    actions   = ["xray:PutTraceSegments"]
    resources = ["*"] # X-Ray has no narrower resource for this action
  }
  statement {
    sid       = "SpansLogGroup"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = [local.spans_log]
  }
}

# --- The model API keys --------------------------------------------------------
# One SecureString per provider in SSM Parameter Store:
#   /analyst-agents/<env>/groq-api-key, /analyst-agents/<env>/openrouter-api-key
# They are created and set with the AWS CLI only (README), never by Terraform:
# the AWS provider reads a parameter's decrypted value back on every refresh and
# saves it in the state file, so even a placeholder plus ignore_changes would
# copy the real key into state. Terraform only grants read access, by name.
locals {
  key_arns = "arn:aws:ssm:${var.region}:${var.account_id}:parameter/analyst-agents/${var.env}/*-api-key"
}

# Phase 3 created the OpenRouter slot with Terraform. Forget it without deleting
# it, so the key already stored there stays.
removed {
  from = aws_ssm_parameter.model_key
  lifecycle {
    destroy = false
  }
}

# --- Who may use the roles: only the Lambda service -------------------------
data "aws_iam_policy_document" "lambda_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

# --- What each role may do --------------------------------------------------
# Used by the api function (submit and status, Phase 4)
data "aws_iam_policy_document" "submit" {
  statement {
    sid       = "RunRecords"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
    resources = [var.runs_table_arn]
  }
  statement {
    sid       = "QueueRuns"
    actions   = ["sqs:SendMessage"]
    resources = [local.queue_arn]
  }
  statement {
    sid       = "ReportLinks" # a presigned link carries the signer's permission
    actions   = ["s3:GetObject"]
    resources = ["${var.reports_bucket_arn}/reports/*"]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.logs}-api:*"]
  }
  # Phase 9, the web app: a user's history and the daily limit (by_owner), the Ops page (by_day)
  statement {
    sid       = "RunIndexes"
    actions   = ["dynamodb:Query"]
    resources = ["${var.runs_table_arn}/index/by_owner", "${var.runs_table_arn}/index/by_day"]
  }
  # The Ops page (admins only, checked in the function): read-only views of the pipeline
  statement {
    sid       = "OpsQueues"
    actions   = ["sqs:GetQueueAttributes"]
    resources = [local.queue_arn, "${local.queue_arn}-dlq"]
  }
  statement {
    sid       = "OpsAlarms" # read-only; listing by name prefix can't be scoped to alarm ARNs (tried: AccessDenied)
    actions   = ["cloudwatch:DescribeAlarms"]
    resources = ["*"]
  }
  statement {
    sid       = "OpsRelease"
    actions   = ["lambda:GetAlias", "lambda:GetFunction"]
    resources = ["arn:aws:lambda:${var.region}:${var.account_id}:function:${local.prefix}-orchestrator*"]
  }
  statement {
    sid       = "OpsLatestEval"
    actions   = ["logs:FilterLogEvents"]
    resources = ["${local.logs}-evaluator:*"]
  }
}

data "aws_iam_policy_document" "orchestrator" {
  statement {
    sid       = "RunRecords"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem"]
    resources = [var.runs_table_arn]
  }
  statement {
    sid       = "ReadData"
    actions   = ["s3:GetObject"]
    resources = ["${var.data_bucket_arn}/*"]
  }
  statement {
    sid       = "ListData"
    actions   = ["s3:ListBucket"]
    resources = [var.data_bucket_arn]
  }
  statement {
    sid       = "WriteReports"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${var.reports_bucket_arn}/reports/*"]
  }
  statement {
    sid       = "TakeRuns"
    actions   = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"]
    resources = [local.queue_arn]
  }
  statement {
    sid = "CallMcpServers" # Phase 5: catalog and storage behind IAM-only function URLs
    # a function URL with AWS_IAM auth needs both actions for the caller
    actions = ["lambda:InvokeFunctionUrl", "lambda:InvokeFunction"]
    resources = ["arn:aws:lambda:${var.region}:${var.account_id}:function:${local.prefix}-catalog",
    "arn:aws:lambda:${var.region}:${var.account_id}:function:${local.prefix}-storage"]
  }
  statement {
    sid       = "CallSandbox" # Phase 5: the Analyst's code runs in its own function
    actions   = ["lambda:InvokeFunction"]
    resources = ["arn:aws:lambda:${var.region}:${var.account_id}:function:${local.prefix}-sandbox"]
  }
  statement {
    sid       = "ReadModelKeys"
    actions   = ["ssm:GetParameter"]
    resources = [local.key_arns]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.logs}-orchestrator:*"]
  }
}

# The sandbox runs code an LLM wrote: it gets the least of all.
data "aws_iam_policy_document" "sandbox" {
  statement {
    sid       = "ReadData"
    actions   = ["s3:GetObject"]
    resources = ["${var.data_bucket_arn}/*"]
  }
  statement {
    sid       = "ListData"
    actions   = ["s3:ListBucket"]
    resources = [var.data_bucket_arn]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.logs}-sandbox:*"]
  }
  # What Lambda needs to put the function in the private subnets (the same actions as
  # AWS's AWSLambdaVPCAccessExecutionRole, without its logs:* on every log group).
  # These EC2 calls can't be made from inside the sandbox: its network reaches S3 only.
  statement {
    sid = "PrivateSubnets"
    actions = ["ec2:CreateNetworkInterface", "ec2:DescribeNetworkInterfaces", "ec2:DescribeSubnets",
    "ec2:DeleteNetworkInterface", "ec2:AssignPrivateIpAddresses", "ec2:UnassignPrivateIpAddresses"]
    resources = ["*"] # these actions don't support narrower resources
  }
}

# The catalog server (Phase 5): everything it needs is in the image. Logs only.
data "aws_iam_policy_document" "catalog" {
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.logs}-catalog:*"]
  }
}

# The storage server (Phase 5): reports only, under reports/.
data "aws_iam_policy_document" "storage" {
  statement {
    sid       = "Reports"
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${var.reports_bucket_arn}/reports/*"]
  }
  statement {
    sid       = "ListReports"
    actions   = ["s3:ListBucket"]
    resources = [var.reports_bucket_arn]
    condition {
      test     = "StringLike"
      variable = "s3:prefix"
      values   = ["reports/*"]
    }
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.logs}-storage:*"]
  }
}

# Each traced function: its own permissions + sending spans
data "aws_iam_policy_document" "orchestrator_all" {
  source_policy_documents = [data.aws_iam_policy_document.orchestrator.json, data.aws_iam_policy_document.spans.json]
}

data "aws_iam_policy_document" "catalog_all" {
  source_policy_documents = [data.aws_iam_policy_document.catalog.json, data.aws_iam_policy_document.spans.json]
}

data "aws_iam_policy_document" "storage_all" {
  source_policy_documents = [data.aws_iam_policy_document.storage.json, data.aws_iam_policy_document.spans.json]
}

# The nightly evaluator (6.6): answers questions like the orchestrator, but has no
# queue, no runs table and saves no reports.
data "aws_iam_policy_document" "evaluator" {
  statement {
    sid       = "ReadData"
    actions   = ["s3:GetObject"]
    resources = ["${var.data_bucket_arn}/*"]
  }
  statement {
    sid       = "ListData"
    actions   = ["s3:ListBucket"]
    resources = [var.data_bucket_arn]
  }
  statement {
    sid       = "ReadModelKeys"
    actions   = ["ssm:GetParameter"]
    resources = [local.key_arns]
  }
  statement {
    sid     = "CallSandboxAndCatalog"
    actions = ["lambda:InvokeFunction", "lambda:InvokeFunctionUrl"]
    resources = ["arn:aws:lambda:${var.region}:${var.account_id}:function:${local.prefix}-sandbox",
    "arn:aws:lambda:${var.region}:${var.account_id}:function:${local.prefix}-catalog"]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.logs}-evaluator:*"]
  }
}

data "aws_iam_policy_document" "evaluator_all" {
  source_policy_documents = [data.aws_iam_policy_document.evaluator.json, data.aws_iam_policy_document.spans.json]
}

data "aws_iam_policy_document" "sweeper" {
  statement {
    sid       = "FindExpiredLeases"
    actions   = ["dynamodb:Query"]
    resources = ["${var.runs_table_arn}/index/active_leases"]
  }
  statement {
    sid       = "RequeueRuns"
    actions   = ["dynamodb:GetItem", "dynamodb:UpdateItem"]
    resources = [var.runs_table_arn]
  }
  statement {
    sid       = "SendRequeued"
    actions   = ["sqs:SendMessage"]
    resources = [local.queue_arn]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.logs}-sweeper:*"]
  }
}

locals {
  policies = {
    submit       = data.aws_iam_policy_document.submit.json
    orchestrator = data.aws_iam_policy_document.orchestrator_all.json
    sandbox      = data.aws_iam_policy_document.sandbox.json
    sweeper      = data.aws_iam_policy_document.sweeper.json
    catalog      = data.aws_iam_policy_document.catalog_all.json
    storage      = data.aws_iam_policy_document.storage_all.json
    evaluator    = data.aws_iam_policy_document.evaluator_all.json
  }
}

resource "aws_iam_role" "this" {
  for_each           = local.policies
  name               = "${local.prefix}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.lambda_trust.json
}

resource "aws_iam_role_policy" "this" {
  for_each = local.policies
  name     = "${each.key}-permissions"
  role     = aws_iam_role.this[each.key].id
  policy   = each.value
}

output "role_arns" {
  value = { for k, r in aws_iam_role.this : k => r.arn }
}

output "model_key_names" {
  value = { for k in ["groq", "openrouter"] : k => "/analyst-agents/${var.env}/${k}-api-key" }
}
