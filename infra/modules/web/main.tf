# Phase 9: hosting for the web app (web/): a private S3 bucket behind CloudFront.
#
# The bucket is never public: CloudFront reads it with Origin Access Control
# (SigV4-signed requests that only this distribution can make). HTTPS only.
# The app is a single-page app: unknown paths (/runs/abc) get index.html, and the
# app's router shows the page. One build serves every environment; each one's
# settings (API URL, sign-in) are in config.json, written at deploy
# (infra/scripts/deploy_web.sh).
# Cost: CloudFront's free tier covers 1 TB and 10 million requests a month.

variable "env" {
  type = string
}

variable "force_destroy" {
  type    = bool
  default = true
}

locals {
  prefix = "analyst-agents-${var.env}"
}

data "aws_caller_identity" "me" {}

resource "aws_s3_bucket" "site" {
  bucket        = "${local.prefix}-web-${data.aws_caller_identity.me.account_id}"
  force_destroy = var.force_destroy # the site is rebuilt from git on every deploy
}

resource "aws_s3_bucket_public_access_block" "site" {
  bucket                  = aws_s3_bucket.site.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "site" {
  bucket = aws_s3_bucket.site.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_cloudfront_origin_access_control" "site" {
  name                              = "${local.prefix}-web"
  origin_access_control_origin_type = "s3"
  signing_behavior                  = "always"
  signing_protocol                  = "sigv4"
}

# Security headers on every response: HSTS, no framing, no MIME sniffing, a strict
# referrer policy, and a content security policy that allows only this site, the
# API, Cognito and the S3 links to reports.
resource "aws_cloudfront_response_headers_policy" "site" {
  name = "${local.prefix}-web-security"
  security_headers_config {
    strict_transport_security {
      access_control_max_age_sec = 31536000
      include_subdomains         = true
      override                   = true
    }
    frame_options {
      frame_option = "DENY"
      override     = true
    }
    content_type_options {
      override = true
    }
    referrer_policy {
      referrer_policy = "strict-origin-when-cross-origin"
      override        = true
    }
    content_security_policy {
      content_security_policy = join("; ", [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: https://*.amazonaws.com",
        "connect-src 'self' https://*.amazonaws.com https://*.amazoncognito.com",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self' https://*.amazoncognito.com",
      ])
      override = true
    }
  }
}

resource "aws_cloudfront_distribution" "site" {
  enabled             = true
  comment             = "${local.prefix} web app"
  default_root_object = "index.html"
  price_class         = "PriceClass_100" # North America and Europe edges only: the cheapest

  origin {
    origin_id                = "site"
    domain_name              = aws_s3_bucket.site.bucket_regional_domain_name
    origin_access_control_id = aws_cloudfront_origin_access_control.site.id
  }

  default_cache_behavior {
    target_origin_id           = "site"
    viewer_protocol_policy     = "redirect-to-https"
    allowed_methods            = ["GET", "HEAD"]
    cached_methods             = ["GET", "HEAD"]
    compress                   = true
    cache_policy_id            = "658327ea-f89d-4fab-a63d-7e88639e58f6" # AWS managed: CachingOptimized (honours Cache-Control)
    response_headers_policy_id = aws_cloudfront_response_headers_policy.site.id
  }

  # A single-page app: paths like /runs/abc aren't files. S3 answers 403 for a
  # missing key (the bucket can't be listed), so both go to the app.
  custom_error_response {
    error_code            = 403
    response_code         = 200
    response_page_path    = "/index.html"
    error_caching_min_ttl = 0
  }
  custom_error_response {
    error_code            = 404
    response_code         = 200
    response_page_path    = "/index.html"
    error_caching_min_ttl = 0
  }

  restrictions {
    geo_restriction {
      restriction_type = "none"
    }
  }

  viewer_certificate {
    cloudfront_default_certificate = true
    minimum_protocol_version       = "TLSv1.2_2021"
  }
}

data "aws_iam_policy_document" "site" {
  statement {
    sid       = "CloudFrontOnly"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.site.arn}/*"]
    principals {
      type        = "Service"
      identifiers = ["cloudfront.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "AWS:SourceArn"
      values   = [aws_cloudfront_distribution.site.arn]
    }
  }
}

resource "aws_s3_bucket_policy" "site" {
  bucket     = aws_s3_bucket.site.id
  policy     = data.aws_iam_policy_document.site.json
  depends_on = [aws_s3_bucket_public_access_block.site]
}

output "bucket" {
  value = aws_s3_bucket.site.bucket
}

output "distribution_id" {
  value = aws_cloudfront_distribution.site.id
}

output "url" {
  value = "https://${aws_cloudfront_distribution.site.domain_name}/"
}
