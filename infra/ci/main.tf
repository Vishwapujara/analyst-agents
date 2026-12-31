# Phase 7, step 7.2: GitHub Actions deploys with no stored AWS keys.
#
# GitHub's OIDC provider issues each workflow run a short-lived token that says
# which repo, branch, PR or environment it is. AWS trusts that provider and lets
# a run assume a role only if the token's claims match. Nothing long-lived to
# leak, rotate or forget: the credentials last one job (1 hour at most).
#
#   role                  who may assume it                               can
#   analyst-agents-ci-plan    pull requests of this repo                  read everything (terraform plan), the
#                                                                         state bucket's lock files; never the model keys
#   analyst-agents-ci-deploy  this repo's "dev" and "prod" environments   deploy: everything except IAM, Organizations,
#                             (GitHub environments: main branch only)     account settings (PowerUserAccess), plus IAM
#                                                                         for analyst-agents-* roles only
#
# Applied by hand once (it's what lets CI apply everything else):
#   terraform -chdir=infra/ci init && terraform -chdir=infra/ci apply

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
  backend "s3" {
    bucket       = "analyst-agents-tfstate-342718283169"
    key          = "ci/terraform.tfstate"
    region       = "us-east-1"
    use_lockfile = true
  }
}

provider "aws" {
  region = "us-east-1"
  default_tags {
    tags = { project = "analyst-agents", env = "ci", managed_by = "terraform" }
  }
}

# GitHub's "immutable subject" format (this repo uses it): owner and repo with their
# numeric IDs, so a renamed repo or a new one with the same name can't match.
# `gh api repos/<owner>/<repo>/actions/oidc/customization/sub` shows the prefix.
variable "repo" {
  type    = string
  default = "Vishwapujara@145979397/analyst-agents@1498072885"
}

data "aws_caller_identity" "me" {}

locals {
  account = data.aws_caller_identity.me.account_id
  state   = "arn:aws:s3:::analyst-agents-tfstate-${local.account}"
}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}

data "aws_iam_policy_document" "trust" {
  for_each = {
    plan   = ["repo:${var.repo}:pull_request"]
    deploy = ["repo:${var.repo}:environment:dev", "repo:${var.repo}:environment:prod"]
  }
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals" # exact claims: no wildcards, no other repo or branch
      variable = "token.actions.githubusercontent.com:sub"
      values   = each.value
    }
  }
}

resource "aws_iam_role" "ci" {
  for_each             = data.aws_iam_policy_document.trust
  name                 = "analyst-agents-ci-${each.key}"
  assume_role_policy   = each.value.json
  max_session_duration = 3600
}

# --- plan: read-only --------------------------------------------------------------------
resource "aws_iam_role_policy_attachment" "plan_read" {
  role       = aws_iam_role.ci["plan"].name
  policy_arn = "arn:aws:iam::aws:policy/ReadOnlyAccess"
}

data "aws_iam_policy_document" "plan" {
  statement {
    sid       = "StateLockFiles" # terraform plan takes the state lock: a .tflock file next to the state
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.state}/*.tflock"]
  }
  statement {
    sid       = "NoKeyValues" # ReadOnlyAccess can't decrypt them anyway; this makes it explicit
    effect    = "Deny"
    actions   = ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"]
    resources = ["arn:aws:ssm:us-east-1:${local.account}:parameter/analyst-agents/*/*-api-key"]
  }
}

resource "aws_iam_role_policy" "plan" {
  name   = "plan-extras"
  role   = aws_iam_role.ci["plan"].id
  policy = data.aws_iam_policy_document.plan.json
}

# --- deploy: everything but IAM, plus IAM for our own roles ----------------------------
resource "aws_iam_role_policy_attachment" "deploy_power" {
  role       = aws_iam_role.ci["deploy"].name
  policy_arn = "arn:aws:iam::aws:policy/PowerUserAccess" # excludes iam:*, organizations:*, account:*
}

data "aws_iam_policy_document" "deploy" {
  statement {
    sid = "OurRolesOnly"
    actions = ["iam:CreateRole", "iam:DeleteRole", "iam:UpdateRole", "iam:TagRole", "iam:UntagRole",
      "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:AttachRolePolicy", "iam:DetachRolePolicy",
    "iam:UpdateAssumeRolePolicy", "iam:PassRole"]
    resources = ["arn:aws:iam::${local.account}:role/analyst-agents-dev-*",
    "arn:aws:iam::${local.account}:role/analyst-agents-prod-*"]
  }
  statement {
    sid       = "ReadIam" # terraform refreshes the roles it manages
    actions   = ["iam:Get*", "iam:List*"]
    resources = ["*"]
  }
  statement {
    sid       = "ServiceLinkedRoles" # Lambda in a VPC, CodeDeploy: AWS creates these once
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["*"]
  }
  statement {
    sid    = "NotTheCiRolesThemselves" # CI can't widen its own permissions
    effect = "Deny"
    actions = ["iam:PutRolePolicy", "iam:AttachRolePolicy", "iam:UpdateAssumeRolePolicy",
    "iam:DeleteRole", "iam:CreateRole"]
    resources = ["arn:aws:iam::${local.account}:role/analyst-agents-ci-*"]
  }
  statement {
    sid       = "NeverTheStateBucketItself" # the history of every environment
    effect    = "Deny"
    actions   = ["s3:DeleteBucket", "s3:PutBucketPolicy", "s3:PutLifecycleConfiguration"]
    resources = [local.state]
  }
}

resource "aws_iam_role_policy" "deploy" {
  name   = "deploy-iam"
  role   = aws_iam_role.ci["deploy"].id
  policy = data.aws_iam_policy_document.deploy.json
}

output "plan_role_arn" {
  value = aws_iam_role.ci["plan"].arn
}

output "deploy_role_arn" {
  value = aws_iam_role.ci["deploy"].arn
}
