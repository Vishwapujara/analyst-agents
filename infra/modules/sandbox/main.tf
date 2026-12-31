# The sandbox function (Phase 5, step 5.2): runs the Analyst's code and nothing else.
#
# Same image as the other functions, its own handler. It sits in the private
# subnets of infra/modules/network: no internet, only the S3 endpoint (which
# allows reading the data bucket and nothing else). Its role can read the data
# and write logs: no keys, no queue, no table, no reports. The orchestrator calls
# it with Lambda's Invoke API, signed with the orchestrator's IAM role.

variable "env" {
  type = string
}

variable "image_uri" {
  type        = string
  description = "The same image the pipeline functions run (repository:tag)"
}

variable "role_arn" {
  type = string
}

variable "data_bucket" {
  type = string
}

variable "subnet_ids" {
  type = list(string)
}

variable "security_group_id" {
  type = string
}

locals {
  prefix = "analyst-agents-${var.env}"
}

resource "aws_cloudwatch_log_group" "sandbox" {
  name              = "/aws/lambda/${local.prefix}-sandbox"
  retention_in_days = 14
}

resource "aws_lambda_function" "sandbox" {
  function_name = "${local.prefix}-sandbox"
  role          = var.role_arn
  package_type  = "Image"
  image_uri     = var.image_uri
  architectures = ["arm64"]
  memory_size   = 1536 # the code may use 1024 MB (the runner's limit) plus the runtime
  timeout       = 90   # the runner stops code at 60 s; the rest is the cold start and the data download
  ephemeral_storage {
    size = 1024 # /tmp: the tables (~31 MB) and the code's working folders
  }
  image_config {
    command = ["services.sandbox.handler.handler"]
  }
  vpc_config {
    subnet_ids         = var.subnet_ids
    security_group_ids = [var.security_group_id]
  }
  environment {
    variables = {
      ENV              = var.env
      DATA_BUCKET      = var.data_bucket
      DATA_VERSION     = "v1"
      ANALYST_DATA_DIR = "/tmp/data/parquet"
      MPLCONFIGDIR     = "/tmp/mpl"
    }
  }
  depends_on = [aws_cloudwatch_log_group.sandbox]
}

output "function_name" {
  value = aws_lambda_function.sandbox.function_name
}

output "function_arn" {
  value = aws_lambda_function.sandbox.arn
}
