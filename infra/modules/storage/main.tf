# Step 3.2: the data bucket (Parquet tables, dictionary, views; read-only for the agents)
# and the reports bucket (one folder per run). Private, encrypted, HTTPS only.

variable "env" {
  type = string
}

variable "account_id" {
  type = string
}

variable "force_destroy" {
  type        = bool
  default     = false
  description = "true in dev only: lets terraform destroy delete buckets that still hold files"
}

variable "report_days" {
  type        = number
  default     = 30
  description = "Reports are deleted after this many days, so the bucket can't grow into a cost"
}

locals {
  buckets = toset(["data", "reports"])
}

resource "aws_s3_bucket" "this" {
  for_each      = local.buckets
  bucket        = "analyst-agents-${var.env}-${each.key}-${var.account_id}"
  force_destroy = var.force_destroy
}

resource "aws_s3_bucket_public_access_block" "this" {
  for_each                = aws_s3_bucket.this
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "this" {
  for_each = aws_s3_bucket.this
  bucket   = each.value.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256" # SSE-S3: free; why not KMS is in ADR-19
    }
  }
}

# Refuse plain-HTTP requests ("TLS everywhere", design.md 0.5)
data "aws_iam_policy_document" "https_only" {
  for_each = aws_s3_bucket.this
  statement {
    sid       = "DenyInsecureTransport"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [each.value.arn, "${each.value.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "https_only" {
  for_each   = aws_s3_bucket.this
  bucket     = each.value.id
  policy     = data.aws_iam_policy_document.https_only[each.key].json
  depends_on = [aws_s3_bucket_public_access_block.this]
}

resource "aws_s3_bucket_lifecycle_configuration" "reports" {
  bucket = aws_s3_bucket.this["reports"].id
  rule {
    id     = "expire-old-reports"
    status = "Enabled"
    filter {}
    expiration {
      days = var.report_days
    }
  }
}

output "bucket_names" {
  value = { for k, b in aws_s3_bucket.this : k => b.bucket }
}

output "bucket_arns" {
  value = { for k, b in aws_s3_bucket.this : k => b.arn }
}
