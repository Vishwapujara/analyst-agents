# Phase 9: sign-in for the web app (Amazon Cognito).
#
# Anyone can sign up with an email address, which Cognito verifies with a code
# before the account works. The model provider's free quota is protected by
# daily limits in the API (per user and for the whole site), not by who can
# sign up. Admins are still created by hand (infra/scripts/web_user.sh) and put
# in the "admins" group, which also sees the Ops page.
#
# The browser signs in through Cognito's hosted page (OAuth 2.0 authorization
# code + PKCE; the app client has no secret, because a browser can't keep one)
# and sends the ID token to the API, whose Cognito authorizer checks it.
# Lite tier: free for the first 10,000 monthly active users.

variable "env" {
  type = string
}

variable "site_url" {
  type        = string
  description = "The web app's URL (CloudFront), where Cognito sends the user back after sign-in"
}

variable "local_dev_url" {
  type    = string
  default = "http://localhost:5173/"
}

locals {
  prefix    = "analyst-agents-${var.env}"
  callbacks = [var.site_url, var.local_dev_url]
}

data "aws_caller_identity" "me" {}

resource "aws_cognito_user_pool" "this" {
  name           = "${local.prefix}-users"
  user_pool_tier = "LITE"

  admin_create_user_config {
    allow_admin_create_user_only = false # self sign-up, with a verified email
    invite_message_template {
      email_subject = "Your analyst-agents account"
      email_message = "Your analyst-agents account is ready. Username: {username} Temporary password: {####} You'll choose a new password when you first sign in."
      sms_message   = "analyst-agents: username {username}, temporary password {####}"
    }
  }

  username_attributes      = ["email"]
  auto_verified_attributes = ["email"] # a code is emailed at sign-up; unverified accounts can't sign in

  verification_message_template {
    default_email_option = "CONFIRM_WITH_CODE"
    email_subject        = "Your analyst-agents verification code"
    email_message        = "Your analyst-agents verification code is {####}"
  }

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = false
    temporary_password_validity_days = 7
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  deletion_protection = var.env == "prod" ? "ACTIVE" : "INACTIVE"
}

resource "aws_cognito_user_group" "admins" {
  name         = "admins"
  user_pool_id = aws_cognito_user_pool.this.id
  description  = "Can see the Ops page"
}

# The hosted sign-in page's address: https://<prefix>.auth.<region>.amazoncognito.com
resource "aws_cognito_user_pool_domain" "this" {
  domain                = "${local.prefix}-${substr(data.aws_caller_identity.me.account_id, 8, 4)}"
  user_pool_id          = aws_cognito_user_pool.this.id
  managed_login_version = 1 # the classic hosted UI: no branding resource needed
}

# The sign-in page's look, matched to the web app (the classic hosted UI allows
# only a fixed set of CSS classes and properties, and a logo up to 100 KB).
# No client_id: it applies to every app client of the pool.
resource "aws_cognito_user_pool_ui_customization" "this" {
  user_pool_id = aws_cognito_user_pool_domain.this.user_pool_id # the domain must exist first
  css          = file("${path.module}/hosted-ui.css")
  image_file   = filebase64("${path.module}/logo.png")
}

resource "aws_cognito_user_pool_client" "web" {
  name                                 = "${local.prefix}-web"
  user_pool_id                         = aws_cognito_user_pool.this.id
  generate_secret                      = false # a browser can't keep a secret: PKCE instead
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email", "profile"]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = local.callbacks
  logout_urls                          = local.callbacks
  prevent_user_existence_errors        = "ENABLED"
  enable_token_revocation              = true
  explicit_auth_flows                  = ["ALLOW_REFRESH_TOKEN_AUTH"]
  id_token_validity                    = 60 # minutes
  access_token_validity                = 60
  refresh_token_validity               = 7 # days
  token_validity_units {
    id_token      = "minutes"
    access_token  = "minutes"
    refresh_token = "days"
  }
}

output "user_pool_id" {
  value = aws_cognito_user_pool.this.id
}

output "user_pool_arn" {
  value = aws_cognito_user_pool.this.arn
}

output "client_id" {
  value = aws_cognito_user_pool_client.web.id
}

output "domain" {
  value = "${aws_cognito_user_pool_domain.this.domain}.auth.${split("_", aws_cognito_user_pool.this.id)[0]}.amazoncognito.com"
}
