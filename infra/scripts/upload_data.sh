#!/usr/bin/env bash
# Upload the built tables, the data dictionary and the views to the data bucket (step 3.2).
# Data isn't infrastructure, so it goes up with this script, not with Terraform.
# Usage, from the repo root: infra/scripts/upload_data.sh dev|prod
set -euo pipefail
ENV="${1:?usage: infra/scripts/upload_data.sh dev|prod}"
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="analyst-agents-${ENV}-data-${ACCOUNT}"
PREFIX="s3://${BUCKET}/v1" # data version 1: the cache key uses it (step 4.9)

# The agents never read the raw file (the sandbox skips it too)
aws s3 sync data/parquet/ "${PREFIX}/parquet/" --exclude "online_retail_raw.parquet" --delete
aws s3 cp data/dictionary.yaml "${PREFIX}/dictionary.yaml"
aws s3 cp data/sales_lines.sql "${PREFIX}/sales_lines.sql"
aws s3 cp data/return_lines.sql "${PREFIX}/return_lines.sql"
echo "uploaded to ${PREFIX}"
