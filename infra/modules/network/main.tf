# Phase 5, step 5.2: the sandbox's network. Private subnets with NO route to the
# internet: no internet gateway, no NAT gateway (which would also cost ~$33/month
# idle). The only way out is an S3 gateway endpoint (free), and its policy only
# allows reading the data bucket. The AI-written code runs here (ADR-5).
#
#   VPC 10.20.0.0/16
#   ├── private subnet a (us-east-1a) ─┐
#   └── private subnet b (us-east-1b) ─┴─ route table: local traffic + S3 endpoint, nothing else
#   security group: no inbound; outbound HTTPS to S3's address list only

variable "env" {
  type = string
}

variable "region" {
  type = string
}

variable "data_bucket_arn" {
  type = string
}

locals {
  prefix = "analyst-agents-${var.env}"
  azs    = ["${var.region}a", "${var.region}b"] # two zones: Lambda keeps running if one has trouble
}

resource "aws_vpc" "this" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_support   = true # needed to resolve the S3 endpoint's name
  enable_dns_hostnames = true
  tags                 = { Name = "${local.prefix}-sandbox" }
}

resource "aws_subnet" "private" {
  count             = length(local.azs)
  vpc_id            = aws_vpc.this.id
  cidr_block        = "10.20.${count.index}.0/24"
  availability_zone = local.azs[count.index]
  tags              = { Name = "${local.prefix}-sandbox-${local.azs[count.index]}" }
}

# No 0.0.0.0/0 route: there's nowhere to send internet traffic
resource "aws_route_table" "private" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${local.prefix}-sandbox-private" }
}

resource "aws_route_table_association" "private" {
  count          = length(aws_subnet.private)
  subnet_id      = aws_subnet.private[count.index].id
  route_table_id = aws_route_table.private.id
}

# The one way out: S3, and through this endpoint only the data bucket, read-only
data "aws_iam_policy_document" "s3_endpoint" {
  statement {
    sid     = "ReadTheDataOnly"
    actions = ["s3:GetObject", "s3:ListBucket"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    resources = [var.data_bucket_arn, "${var.data_bucket_arn}/*"]
  }
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.this.id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway" # free (interface endpoints cost ~$7/month each)
  route_table_ids   = [aws_route_table.private.id]
  policy            = data.aws_iam_policy_document.s3_endpoint.json
  tags              = { Name = "${local.prefix}-s3" }
}

resource "aws_security_group" "sandbox" {
  name        = "${local.prefix}-sandbox"
  description = "The sandbox Lambda: nothing in, HTTPS to S3 only"
  vpc_id      = aws_vpc.this.id
  tags        = { Name = "${local.prefix}-sandbox" }
}

resource "aws_vpc_security_group_egress_rule" "s3" {
  security_group_id = aws_security_group.sandbox.id
  description       = "HTTPS to S3 only, via the gateway endpoint prefix list"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  prefix_list_id    = aws_vpc_endpoint.s3.prefix_list_id
}

output "subnet_ids" {
  value = aws_subnet.private[*].id
}

output "security_group_id" {
  value = aws_security_group.sandbox.id
}

output "vpc_id" {
  value = aws_vpc.this.id
}
