# Step 3.3: the runs table, designed from its access patterns (ADR-20).
#
#   1. status of one run by ID          GetItem    pk = RUN#<id>  (strongly consistent)
#   2. claim / move stage / renew lease  conditional UpdateItem on RUN#<id>
#   3. was this question answered?       GetItem    pk = CACHE#<hash(question, data version, release)>
#   4. runs whose lease has expired      Query on the sparse index active_leases (sweeper)
#   5. a user's past runs, newest first Query on by_owner  (owner = Cognito user ID)       (web app, Phase 9)
#   6. every run of a day, newest first  Query on by_day    (day = "YYYY-MM-DD", UTC)     (Ops page, Phase 9)
#
# One table, partition key only. Run IDs are random, so writes spread evenly (no hot partition).
# by_day puts a whole day in one index partition: fine at this volume (a partition takes
# 1,000 writes a second); at 100x it would get a shard suffix, like active_leases.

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
    name = "owner"
    type = "S"
  }
  attribute {
    name = "day"
    type = "S"
  }
  attribute {
    name = "created_at" # epoch seconds
    type = "N"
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

  # Phase 9: the web app's history and the Ops page. Both sparse: only items with the
  # key attributes are indexed (cache entries have neither).
  global_secondary_index {
    name            = "by_owner"
    projection_type = "ALL"
    key_schema {
      attribute_name = "owner"
      key_type       = "HASH"
    }
    key_schema {
      attribute_name = "created_at"
      key_type       = "RANGE"
    }
  }
  global_secondary_index {
    name            = "by_day"
    projection_type = "ALL"
    key_schema {
      attribute_name = "day"
      key_type       = "HASH"
    }
    key_schema {
      attribute_name = "created_at"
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
