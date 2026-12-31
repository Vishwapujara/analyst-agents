# Where this environment's Terraform state lives (step 3.1).
# A backend block can't use variables, so the bucket name is written out.
# One state file per environment: an apply in one can never touch the other.
terraform {
  backend "s3" {
    bucket       = "analyst-agents-tfstate-342718283169"
    key          = "prod/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true # S3's own lock file: two applies at once can't corrupt the state
  }
}
