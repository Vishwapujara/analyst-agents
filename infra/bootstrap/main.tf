# Account-wide setup, run once (Phase 3, step 3.0).
# Things here cover the whole AWS account, not dev or prod:
#   3.0  the monthly budget with email alerts
#   3.1  (next) the bucket that holds Terraform's state

# 1. Which Terraform and which provider (plugin) version this code needs
terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0" # any 6.x, never a 7.0 that might break things
    }
  }
}

# 2. The AWS provider: region, plus tags added to everything it creates
provider "aws" {
  region = "us-east-1"
  default_tags {
    tags = {
      project    = "analyst-agents"
      managed_by = "terraform"
    }
  }
}

# 3. An input: where alerts go. The value lives in local.auto.tfvars (git-ignored)
variable "alert_email" {
  type        = string
  description = "Email address for budget alerts"
}

# 4. The budget: $5 a month, the user's own limit of $10-20 over the project
resource "aws_budgets_budget" "monthly" {
  name         = "analyst-agents-monthly"
  budget_type  = "COST"
  limit_amount = "5"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  # Count REAL usage, not usage minus credits; otherwise it would always look like $0
  cost_types {
    include_credit = false
    include_refund = false
  }

  # Alert 1: actual spend passes 50% ($2.50)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 50
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  # Alert 2: actual spend passes 80% ($4)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  # Alert 3: AWS forecasts the month will end above $5 (a warning before it happens)
  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.alert_email]
  }
}

output "budget_name" {
  value = aws_budgets_budget.monthly.name
}

# ---------------------------------------------------------------------------
# 3.1  The bucket that holds Terraform's state (its "notebook") for dev and prod.
#      This folder keeps its own small state locally: the bucket can't hold the
#      state of the code that creates it (chicken and egg).
# ---------------------------------------------------------------------------

data "aws_caller_identity" "me" {} # reads the account ID, so the name is unique

resource "aws_s3_bucket" "state" {
  bucket = "analyst-agents-tfstate-${data.aws_caller_identity.me.account_id}" # bucket names are global

  lifecycle {
    prevent_destroy = true # terraform refuses to delete it, even by mistake
  }
}

# Keep every old version of each state file, so a broken one can be restored
resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration {
    status = "Enabled"
  }
}

# Encrypt at rest with S3-managed keys (free; KMS is discussed in ADR-19)
resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# State files can hold sensitive values: never public
resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# Old versions are kept 90 days, then deleted, so the bucket can't grow forever
resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    id     = "expire-old-state-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days = 90
    }
  }
  depends_on = [aws_s3_bucket_versioning.state]
}

output "state_bucket" {
  value = aws_s3_bucket.state.bucket
}

# Phase 8 security review (finding 4): every bucket blocks public access on its
# own, but a new bucket wouldn't by default. The account-level block covers
# any bucket, now or later. No cost.
resource "aws_s3_account_public_access_block" "account" {
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}
