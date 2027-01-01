"""What the cloud functions share (Phase 4): settings, the run record, AWS clients.

The run record lives in the runs table (ADR-20) under pk = "RUN#<run_id>":
    status       queued | running | done | cant_answer | failed
    stage        the latest stage (classify, plan, analyze, ...), message: its status line
    question, created_at, updated_at, reason, answer (was `sentence`, 7.7), report_key, used
    schema_version  so a newer release can read older records (step 4.10b)
Queue messages carry {schema_version, run_id, question}.
"""

import hashlib
import json
import os
import re
import time
from decimal import Decimal
from functools import cache

SCHEMA_VERSION = 1
TERMINAL = {"done", "cant_answer", "failed"}


def env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"environment variable {name} is not set (Terraform sets it on the function)")
    return value


@cache
def clients():
    """boto3 clients, made once per Lambda container (boto3 is part of the Lambda runtime)."""
    import boto3
    from botocore.config import Config
    return {"dynamodb": boto3.resource("dynamodb"), "sqs": boto3.client("sqs"),
            "s3": boto3.client("s3"), "ssm": boto3.client("ssm"),
            # the sandbox function (Phase 5): a run may take 60 s plus a cold start, so a long read timeout,
            # and no SDK retries: a retried run would run the code twice; the pipeline decides instead
            "lambda": boto3.client("lambda", config=Config(read_timeout=150, retries={"max_attempts": 1}))}


# --- 7.7: renaming the run record's `sentence` to `answer`, over three releases -------
# Old and new versions run side by side during a canary, and a rollback puts an
# old one back, so every release must work with what the one before and the one
# after write:
#   R1 expand    write both; read `answer`, or `sentence` if it's missing
#   R2 migrate   backfill `answer` into old records (infra/scripts/backfill_answer.py);
#                read `answer` only
#   R3 contract  stop writing `sentence`
WRITE_ANSWER_AS = ("answer",)      # R3 (contract); R1 and R2 wrote ("answer", "sentence")


def answer_fields(text: str | None) -> dict:
    return {name: text for name in WRITE_ANSWER_AS} if text is not None else {}


def read_answer(item: dict) -> str | None:
    return item.get("answer")      # R2: every record has it (backfilled); R1 also read `sentence`


def table():
    return clients()["dynamodb"].Table(env("RUNS_TABLE"))


def run_key(run_id: str) -> dict:
    return {"pk": f"RUN#{run_id}"}


def now() -> int:
    return int(time.time())


def to_dynamo(value):
    """DynamoDB stores numbers as Decimal, not float."""
    return json.loads(json.dumps(value), parse_float=Decimal)


def from_dynamo(value):
    """Decimals back to int/float, for JSON responses."""
    if isinstance(value, list):
        return [from_dynamo(v) for v in value]
    if isinstance(value, dict):
        return {k: from_dynamo(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def update_run(run_id: str, **fields) -> None:
    """Set fields on a run record (and updated_at)."""
    fields["updated_at"] = now()
    names = {f"#{k}": k for k in fields}
    values = {f":{k}": to_dynamo(v) for k, v in fields.items()}
    table().update_item(Key=run_key(run_id),
                        UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in fields),
                        ExpressionAttributeNames=names, ExpressionAttributeValues=values)


# --- The answer cache (4.9) ---------------------------------------------------------
CACHE_DAYS = 7


def normalize(question: str) -> str:
    """Same question, same key: case, spacing and the final '?' don't matter."""
    return re.sub(r"\s+", " ", question.strip().lower()).rstrip(" ?.!")


def release() -> str:
    return os.environ.get("RELEASE", "unknown")


def cache_key(question: str) -> dict:
    """The question + the data version + the release (code, prompts, models: all in the
    image, whose tag is RELEASE). A new release never serves an old, possibly wrong answer."""
    raw = "|".join([normalize(question), os.environ.get("DATA_VERSION", "v1"), release()])
    return {"pk": "CACHE#" + hashlib.sha256(raw.encode()).hexdigest()}
