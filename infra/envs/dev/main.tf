# The dev environment: calls the shared modules in ../../modules with env = "dev".
# Modules: storage (3.2), runs_table (3.3), iam (3.4), pipeline (4), network, sandbox, mcp_servers (5),
# monitoring (6), web and auth (Phase 9: the web app and its sign-in).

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
  env        = "dev"
  region     = "us-east-1"
  account_id = data.aws_caller_identity.me.account_id
}

module "storage" {
  source        = "../../modules/storage"
  env           = local.env
  account_id    = local.account_id
  force_destroy = true # dev can be torn down with files in it; prod can't
}

module "runs_table" {
  source = "../../modules/runs_table"
  env    = local.env
}

variable "image_tag" {
  type        = string
  description = "Set by infra/scripts/deploy.sh in image_tag.auto.tfvars"
}

module "pipeline" {
  source                = "../../modules/pipeline"
  env                   = local.env
  region                = local.region
  image_tag             = var.image_tag
  runs_table_name       = module.runs_table.name
  data_bucket           = module.storage.bucket_names["data"]
  reports_bucket        = module.storage.bucket_names["reports"]
  api_role_arn          = module.iam.role_arns["submit"]
  orchestrator_role_arn = module.iam.role_arns["orchestrator"]
  sweeper_role_arn      = module.iam.role_arns["sweeper"]
  evaluator_role_arn    = module.iam.role_arns["evaluator"]
  nightly_eval          = true
  model_profile         = "eval" # TEMPORARY (Jan 1, 2027): OpenRouter for the first merge deploy + bad-prompt test; Groq's 100 requests a day were used up. Remove to go back to Groq.
  sandbox_function      = module.sandbox.function_name
  mcp_urls              = module.mcp_servers.urls
  spans_log_group       = "/analyst-agents/${local.env}/spans" # module.monitoring creates it (avoids a cycle)
  web                   = true                                 # Phase 9: the web app: its routes, sign-in and origin
  user_pool_arn         = module.auth.user_pool_arn            # Phase 9: the web app's sign-in
  site_origin           = trimsuffix(module.web.url, "/")
  chaos_enabled         = true # the break-it tests (4.11); never in prod
  force_destroy         = true
}

# Phase 5: the Analyst's code runs in its own function, in a network with no internet
module "network" {
  source          = "../../modules/network"
  env             = local.env
  region          = local.region
  data_bucket_arn = module.storage.bucket_arns["data"]
}

module "sandbox" {
  source            = "../../modules/sandbox"
  env               = local.env
  image_uri         = "${module.pipeline.ecr_repository_url}:${var.image_tag}"
  role_arn          = module.iam.role_arns["sandbox"]
  data_bucket       = module.storage.bucket_names["data"]
  subnet_ids        = module.network.subnet_ids
  security_group_id = module.network.security_group_id
}

module "mcp_servers" {
  source          = "../../modules/mcp_servers"
  env             = local.env
  image_uri       = "${module.pipeline.ecr_repository_url}:${var.image_tag}"
  role_arns       = { catalog = module.iam.role_arns["catalog"], storage = module.iam.role_arns["storage"] }
  reports_bucket  = module.storage.bucket_names["reports"]
  spans_log_group = "/analyst-agents/${local.env}/spans"
}

# Phase 6: metrics, alarms by email, a dashboard, and the spans' log group
# Where alarms go: kept in SSM (set once by CLI), so neither git nor CI holds it
data "aws_ssm_parameter" "alert_email" {
  name = "/analyst-agents/alert-email"
}

module "monitoring" {
  source      = "../../modules/monitoring"
  env         = local.env
  region      = local.region
  alert_email = data.aws_ssm_parameter.alert_email.value
  queue_name  = element(split(":", module.pipeline.queue_arn), 5)
  dlq_name    = element(split(":", module.pipeline.dlq_arn), 5)
  depends_on  = [module.pipeline, module.sandbox, module.mcp_servers]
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

# Phase 9: the web app (web/) and its sign-in
module "web" {
  source = "../../modules/web"
  env    = local.env
}

module "auth" {
  source   = "../../modules/auth"
  env      = local.env
  site_url = module.web.url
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

output "model_key_names" {
  value = module.iam.model_key_names
}

output "api_url" {
  value = module.pipeline.api_url
}

output "api_key_id" {
  value = module.pipeline.api_key_id
}

output "ecr_repository_url" {
  value = module.pipeline.ecr_repository_url
}

output "sandbox_function" {
  value = module.sandbox.function_name
}

output "mcp_urls" {
  value = module.mcp_servers.urls
}

output "dashboard" {
  value = module.monitoring.dashboard_name
}

output "alarm_topic" {
  value = module.monitoring.topic_arn
}

output "orchestrator_function" {
  value = module.pipeline.orchestrator_function
}

output "evaluator_function" {
  value = module.pipeline.evaluator_function
}

output "dlq_url" {
  value = module.pipeline.dlq_url
}

output "web" {
  value = {
    url             = module.web.url
    bucket          = module.web.bucket
    distribution_id = module.web.distribution_id
    api_base_url    = module.pipeline.api_base_url
    user_pool_id    = module.auth.user_pool_id
    client_id       = module.auth.client_id
    auth_domain     = module.auth.domain
  }
}
