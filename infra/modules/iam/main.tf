# Step 3.4: one role per component, each with only what it needs (NFR-14),
# plus the slot for the model provider's API key in SSM Parameter Store.
#
#   role          can                                                       can't
#   submit        runs table: get, put; logs                                data, reports, the key
#   orchestrator  runs table: get, put, update; read data; write reports/*; data writes, deletes, other secrets
#                 read its own key; logs
#   sandbox       read data; write reports/*; logs                          runs table, the key, data writes
#   sweeper       query the active_leases index, update runs; logs          S3, the key
#
# Only what exists now. Queues (Phase 4) and VPC network access (Phase 5) are added then.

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
  # Each Lambda writes logs only to its own log group
  logs = "arn:aws:logs:${var.region}:${var.account_id}:log-group:/aws/lambda/${local.prefix}"
}

# --- The API key slot -------------------------------------------------------
# Terraform creates it with a placeholder; the real key is set with the AWS CLI.
# Anything Terraform sets is saved in its state file as plain text, so the real
# key must never pass through Terraform.
resource "aws_ssm_parameter" "model_key" {
  name        = "/analyst-agents/${var.env}/openrouter-api-key"
  description = "OpenRouter API key for the model layer. Set with the CLI, never in Terraform."
  type        = "SecureString" # encrypted with the free AWS-managed aws/ssm key
  value       = "placeholder-set-with-the-cli"
  lifecycle {
    ignore_changes = [value] # Terraform never overwrites or tracks the real value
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
data "aws_iam_policy_document" "submit" {
  statement {
    sid       = "RunRecords"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem"]
    resources = [var.runs_table_arn]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.logs}-submit:*"]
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
    sid       = "ReadModelKey"
    actions   = ["ssm:GetParameter"]
    resources = [aws_ssm_parameter.model_key.arn]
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
    sid       = "WriteReports"
    actions   = ["s3:PutObject"]
    resources = ["${var.reports_bucket_arn}/reports/*"]
  }
  statement {
    sid       = "Logs"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${local.logs}-sandbox:*"]
  }
}

data "aws_iam_policy_document" "sweeper" {
  statement {
    sid       = "FindExpiredLeases"
    actions   = ["dynamodb:Query"]
    resources = ["${var.runs_table_arn}/index/active_leases"]
  }
  statement {
    sid       = "RequeueRuns"
    actions   = ["dynamodb:UpdateItem"]
    resources = [var.runs_table_arn]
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
    orchestrator = data.aws_iam_policy_document.orchestrator.json
    sandbox      = data.aws_iam_policy_document.sandbox.json
    sweeper      = data.aws_iam_policy_document.sweeper.json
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

output "model_key_name" {
  value = aws_ssm_parameter.model_key.name
}
