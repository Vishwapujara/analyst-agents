"""7.7 R2 (migrate): give every older run record and cache entry an `answer`.

    uv run python infra/scripts/backfill_answer.py dev

Copies `sentence` into `answer` where `answer` is missing. Each write is
conditional (only if `answer` still doesn't exist), so it never overwrites what a
running release wrote in the meantime, and running it twice is harmless.
"""

import sys

import boto3
from botocore.exceptions import ClientError

ENV = sys.argv[1] if len(sys.argv) > 1 else "dev"
table = boto3.resource("dynamodb").Table(f"analyst-agents-{ENV}-runs")
copied = skipped = 0
kwargs = {"FilterExpression": "attribute_exists(sentence) AND attribute_not_exists(answer)",
          "ProjectionExpression": "pk"}
while True:
    page = table.scan(**kwargs)
    for item in page["Items"]:
        try:
            table.update_item(Key={"pk": item["pk"]}, UpdateExpression="SET answer = sentence",
                              ConditionExpression="attribute_exists(sentence) AND attribute_not_exists(answer)")
            copied += 1
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            skipped += 1
    if "LastEvaluatedKey" not in page:
        break
    kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
left = table.scan(Select="COUNT", FilterExpression="attribute_exists(sentence) AND attribute_not_exists(answer)")
print(f"copied {copied}, skipped {skipped} (written meanwhile), still without answer: {left['Count']}")
