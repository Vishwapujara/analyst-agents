# The prod environment: calls the shared modules in ../../modules with env = "prod".
# Modules are added step by step: storage (3.2), runs_table (3.3), iam (3.4).

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = local.region
  default_tags {
    tags = {
      project    = "analyst-agents"
      env        = local.env
      managed_by = "terraform"
    }
  }
}

data "aws_caller_identity" "me" {}

locals {
  env        = "prod"
  region     = "us-east-1"
  account_id = data.aws_caller_identity.me.account_id
}

module "storage" {
  source        = "../../modules/storage"
  env           = local.env
  account_id    = local.account_id
  force_destroy = false # dev can be torn down with files in it; prod can't
}

module "runs_table" {
  source = "../../modules/runs_table"
  env    = local.env
}

module "iam" {
  source             = "../../modules/iam"
  env                = local.env
  region             = local.region
  account_id         = local.account_id
  data_bucket_arn    = module.storage.bucket_arns["data"]
  reports_bucket_arn = module.storage.bucket_arns["reports"]
  runs_table_arn     = module.runs_table.arn
}

output "buckets" {
  value = module.storage.bucket_names
}

output "runs_table" {
  value = module.runs_table.name
}

output "roles" {
  value = module.iam.role_arns
}

output "model_key_name" {
  value = module.iam.model_key_name
}
