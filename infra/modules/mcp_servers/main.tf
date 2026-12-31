# The catalog and storage MCP servers as Lambdas (Phase 5, step 5.1).
#
# One handler (services/mcp_http), two functions; MCP_SERVER picks the server.
# Each has a function URL with auth type AWS_IAM: Lambda rejects any request not
# signed by a role that is allowed to call it. Only the orchestrator is (its role
# gets lambda:InvokeFunctionUrl + lambda:InvokeFunction on these two, in the iam
# module). Not in the private network: they hold nothing secret and the catalog
# needs nothing outside the image; storage reaches S3 with its own narrow role.

variable "env" {
  type = string
}

variable "image_uri" {
  type = string
}

variable "role_arns" {
  type        = map(string)
  description = "catalog and storage: each server's own role"
}

variable "spans_log_group" {
  type    = string
  default = ""
}

variable "reports_bucket" {
  type = string
}

locals {
  prefix = "analyst-agents-${var.env}"
  servers = {
    catalog = { memory = 512, env = {} }
    storage = { memory = 512, env = { REPORTS_BUCKET = var.reports_bucket } }
  }
}

resource "aws_cloudwatch_log_group" "this" {
  for_each          = local.servers
  name              = "/aws/lambda/${local.prefix}-${each.key}"
  retention_in_days = 14
}

resource "aws_lambda_function" "this" {
  for_each      = local.servers
  function_name = "${local.prefix}-${each.key}"
  role          = var.role_arns[each.key]
  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = ["arm64"]
  memory_size   = each.value.memory
  timeout       = 30
  image_config {
    command = ["services.mcp_http.handler.handler"]
  }
  environment {
    variables = merge({ ENV = var.env, MCP_SERVER = each.key, MPLCONFIGDIR = "/tmp/mpl",
    SPANS_LOG_GROUP = var.spans_log_group }, each.value.env)
  }
  depends_on = [aws_cloudwatch_log_group.this]
}

resource "aws_lambda_function_url" "this" {
  for_each           = local.servers
  function_name      = aws_lambda_function.this[each.key].function_name
  authorization_type = "AWS_IAM" # signed requests only (SigV4); no shared secret
}

output "urls" {
  value = { for k, u in aws_lambda_function_url.this : k => u.function_url }
}

output "function_names" {
  value = { for k, f in aws_lambda_function.this : k => f.function_name }
}
