"""A moto DynamoDB with the runs table exactly as Terraform builds it (ADR-20)."""

import boto3
import pytest
from moto import mock_aws

from services import common


@pytest.fixture
def ddb(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    with mock_aws():
        res = boto3.resource("dynamodb")
        t = res.create_table(
            TableName="runs", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": "pk", "AttributeType": "S"},
                                  {"AttributeName": "lease_shard", "AttributeType": "S"},
                                  {"AttributeName": "lease_expires_at", "AttributeType": "N"},
                                  {"AttributeName": "owner", "AttributeType": "S"},
                                  {"AttributeName": "day", "AttributeType": "S"},
                                  {"AttributeName": "created_at", "AttributeType": "N"}],
            GlobalSecondaryIndexes=[{"IndexName": "active_leases",
                                     "KeySchema": [{"AttributeName": "lease_shard", "KeyType": "HASH"},
                                                   {"AttributeName": "lease_expires_at", "KeyType": "RANGE"}],
                                     "Projection": {"ProjectionType": "KEYS_ONLY"}},
                                    # Phase 9: the web app's history and the Ops page
                                    {"IndexName": "by_owner",
                                     "KeySchema": [{"AttributeName": "owner", "KeyType": "HASH"},
                                                   {"AttributeName": "created_at", "KeyType": "RANGE"}],
                                     "Projection": {"ProjectionType": "ALL"}},
                                    {"IndexName": "by_day",
                                     "KeySchema": [{"AttributeName": "day", "KeyType": "HASH"},
                                                   {"AttributeName": "created_at", "KeyType": "RANGE"}],
                                     "Projection": {"ProjectionType": "ALL"}}])
        monkeypatch.setattr(common, "table", lambda: t)
        yield t
