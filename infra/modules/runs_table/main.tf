# Step 3.3: the runs table, designed from its access patterns (ADR-20).
#
#   1. status of one run by ID          GetItem    pk = RUN#<id>  (strongly consistent)
#   2. claim / move stage / renew lease  conditional UpdateItem on RUN#<id>
#   3. was this question answered?       GetItem    pk = CACHE#<hash(question, data version, release)>
#   4. runs whose lease has expired      Query on the sparse index active_leases (sweeper)
#   -  list past runs                    out of scope in v1, not designed for
#
# One table, partition key only. Run IDs are random, so writes spread evenly (no hot partition).

variable "env" {
  type = string
}

resource "aws_dynamodb_table" "runs" {
  name         = "analyst-agents-${var.env}-runs"
  billing_mode = "PAY_PER_REQUEST" # on-demand: $0 when idle
  hash_key     = "pk"

  attribute {
    name = "pk"
    type = "S"
  }

  # Set only while a run is in progress, removed when it ends: the index holds
  # just the live runs, so the sweeper's query stays tiny however many runs pile up.
  attribute {
    name = "lease_shard"
    type = "S"
  }

  attribute {
    name = "lease_expires_at" # epoch seconds
    type = "N"
  }

  global_secondary_index {
    name            = "active_leases"
    projection_type = "KEYS_ONLY"
    key_schema {
      attribute_name = "lease_shard"
      key_type       = "HASH"
    }
    key_schema {
      attribute_name = "lease_expires_at"
      key_type       = "RANGE"
    }
  }

  ttl {
    attribute_name = "expires_at" # cache entries get one; DynamoDB deletes them for free
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.env == "prod" # restore to any second in the last 35 days
  }

  deletion_protection_enabled = var.env == "prod"
}

output "name" {
  value = aws_dynamodb_table.runs.name
}

output "arn" {
  value = aws_dynamodb_table.runs.arn
}
