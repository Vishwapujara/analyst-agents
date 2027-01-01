"""The web app's routes (Phase 9): moto DynamoDB with the real indexes, moto S3, fake ops clients."""

import json
import time
from datetime import datetime, timezone

import boto3
import pytest

from services.api import handler as api
from services.api import web
from services.common import cache_key
from tests.services.fakes import FakeSQS

ALICE = {"sub": "u-alice", "email": "alice@example.com"}
BOB = {"sub": "u-bob", "email": "bob@example.com"}
ADMIN = {"sub": "u-admin", "email": "admin@example.com", "cognito:groups": "[admins]"}


@pytest.fixture
def aws(ddb, monkeypatch):
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket="reports")
    sqs = FakeSQS()
    fake = {"s3": s3, "sqs": sqs}
    for mod in (api, web):
        monkeypatch.setattr(mod, "table", lambda: ddb)
        monkeypatch.setattr(mod, "clients", lambda: fake)
    for k, v in {"RUNS_TABLE": "runs", "QUEUE_URL": "https://queue/analyst-agents-dev-runs",
                 "REPORTS_BUCKET": "reports", "ENV": "dev", "ALLOWED_ORIGIN": "https://site.example",
                 "WEB_DAILY_LIMIT": "3", "SPANS_LOG_GROUP": "/analyst-agents/dev/spans"}.items():
        monkeypatch.setenv(k, v)
    return ddb, s3, sqs


def call(claims, method, path, body=None):
    event = {"httpMethod": method, "resource": "/web/{proxy+}", "pathParameters": {"proxy": path},
             "requestContext": {"authorizer": {"claims": claims} if claims else {}},
             "body": json.dumps(body) if body is not None else None}
    r = api.handler(event)
    return r["statusCode"], json.loads(r["body"]), r["headers"]


def test_a_question_is_recorded_with_its_owner_and_day_and_listed_in_their_history(aws):
    ddb, _, sqs = aws
    code, body, headers = call(ALICE, "POST", "runs", {"question": "What was total revenue in the UK in 2011?"})
    assert code == 202 and len(sqs.sent) == 1
    assert headers["Access-Control-Allow-Origin"] == "https://site.example"
    item = ddb.get_item(Key={"pk": f"RUN#{body['run_id']}"})["Item"]
    assert item["owner"] == "u-alice" and item["owner_email"] == "alice@example.com"
    assert item["day"] == datetime.now(timezone.utc).strftime("%Y-%m-%d")
    code, mine, _ = call(ALICE, "GET", "runs")
    assert code == 200 and [r["run_id"] for r in mine["runs"]] == [body["run_id"]]
    assert call(BOB, "GET", "runs")[1]["runs"] == []


def test_someone_elses_run_is_not_found_but_an_admin_sees_it(aws):
    run_id = call(ALICE, "POST", "runs", {"question": "How many orders were placed in 2010?"})[1]["run_id"]
    assert call(BOB, "GET", f"runs/{run_id}")[0] == 404
    assert call(ALICE, "GET", f"runs/{run_id}")[0] == 200
    code, body, _ = call(ADMIN, "GET", f"runs/{run_id}")
    assert code == 200 and body["owner_email"] == "alice@example.com"
    assert call(ALICE, "GET", "runs/not-a-run-id")[0] == 404


def test_the_daily_limit_stops_the_next_question(aws):
    for year in (2009, 2010, 2011):
        assert call(ALICE, "POST", "runs", {"question": f"How many orders in {year}?"})[0] == 202
    code, body, _ = call(ALICE, "POST", "runs", {"question": "One more?"})
    assert code == 429 and body["limit"] == 3
    assert call(BOB, "POST", "runs", {"question": "How many orders in 2010?"})[0] == 202   # per user


def test_only_questions_that_reach_the_model_count(aws):
    ddb, _, _ = aws
    for year in (2009, 2010):
        assert call(ALICE, "POST", "runs", {"question": f"How many orders in {year}?"})[0] == 202
    for _ in range(3):   # turned away by the rules: 0 model calls
        assert call(ALICE, "POST", "runs", {"question": "What was our profit margin in 2011?"})[0] == 200
    ddb.put_item(Item={**cache_key("How many orders in 2011?"), "run_id": "run-old", "answer": "19,627",
                       "expires_at": int(time.time()) + 3600})
    for _ in range(3):   # answered from the cache
        code, body, _ = call(ALICE, "POST", "runs", {"question": "How many orders in 2011?"})
        assert code == 200 and body["cached"]
    assert web.asked_today("u-alice") == 2
    assert call(ALICE, "POST", "runs", {"question": "How many customers in 2011?"})[0] == 202   # the 3rd


def test_the_site_wide_limit_covers_every_user_but_not_admins_or_the_api_key(aws, monkeypatch):
    monkeypatch.setenv("WEB_SITE_DAILY_LIMIT", "2")
    assert api.submit(json.dumps({"question": "How many orders in 2009?"}))["statusCode"] == 202   # canary/gate
    assert call(ALICE, "POST", "runs", {"question": "How many orders in 2010?"})[0] == 202
    assert call(BOB, "POST", "runs", {"question": "How many orders in 2011?"})[0] == 202
    code, body, _ = call(BOB, "POST", "runs", {"question": "How many customers in 2011?"})
    assert code == 429 and body["limit"] == 2 and "site" in body["error"]
    for _ in range(4):
        assert call(ADMIN, "POST", "runs", {"question": "How many customers in 2010?"})[0] == 202


def test_no_signed_in_user_is_refused(aws):
    assert call(None, "GET", "runs")[0] == 401


def test_the_report_comes_with_links_to_its_files_but_not_to_itself(aws):
    ddb, s3, _ = aws
    s3.put_object(Bucket="reports", Key="reports/run-x/report.md", Body=b"# Report\n![chart](chart.png)")
    ddb.put_item(Item={"pk": "RUN#run-x", "run_id": "run-x", "owner": "u-alice", "status": "done",
                       "report_key": "reports/run-x/report.md", "report_files": ["report.md", "chart.png"]})
    code, body, _ = call(ALICE, "GET", "runs/run-x/report")
    assert code == 200 and body["markdown"].startswith("# Report")
    assert list(body["files"]) == ["chart.png"] and "reports/run-x/chart.png" in body["files"]["chart.png"]
    assert call(BOB, "GET", "runs/run-x/report")[0] == 404


def test_the_catalog_says_what_can_and_cant_be_asked(aws):
    code, body, _ = call(ALICE, "GET", "catalog")
    assert code == 200
    assert "sales_lines" in [t["name"] for t in body["tables"]]
    assert any(o["topic"] == "profit" for o in body["out_of_scope"])
    assert body["examples"]["sales"] and body["examples"]["unanswerable"]


class FakeCloudWatch:
    def describe_alarms(self, AlarmNamePrefix):
        when = datetime(2027, 1, 1, tzinfo=timezone.utc)
        return {"MetricAlarms": [
            {"AlarmName": f"{AlarmNamePrefix}dlq-not-empty", "StateValue": "OK", "StateUpdatedTimestamp": when},
            {"AlarmName": f"{AlarmNamePrefix}runs-failed", "StateValue": "ALARM", "StateReason": "1 failed",
             "StateUpdatedTimestamp": when}]}


class FakeLogs:
    """Two pages, oldest first, like CloudWatch: the latest evaluation is on the last page."""
    def filter_log_events(self, logGroupName, filterPattern, startTime, nextToken=None):
        old = {"event": "eval_finished", "accuracy": 1.0, "correct": 5, "total": 5, "release": "old", "rows": []}
        e = {"event": "eval_finished", "accuracy": 0.8, "correct": 4, "total": 5, "release": "abc",
             "rows": [{"id": "q17", "correct": False, "detail": "failed: rejected"}, {"id": "q03", "correct": True}]}
        if nextToken is None:
            return {"events": [{"timestamp": 1798700000000, "message": "INFO " + json.dumps(old)}], "nextToken": "p2"}
        return {"events": [{"timestamp": 1798800000000, "message": "2027-01-01 INFO " + json.dumps(e)}]}


class BrokenLambda:
    def get_alias(self, **kw):
        raise PermissionError("not allowed")


class FakeQueueAttrs:
    def get_queue_attributes(self, QueueUrl, AttributeNames):
        return {"Attributes": {"ApproximateNumberOfMessages": "2" if QueueUrl.endswith("-dlq") else "0",
                               "ApproximateNumberOfMessagesNotVisible": "1"}}


def test_the_ops_page_is_for_admins_and_survives_one_broken_view(aws, monkeypatch):
    ddb, _, _ = aws
    monkeypatch.setattr(web, "_ops_clients", lambda: {"cloudwatch": FakeCloudWatch(), "logs": FakeLogs(),
                                                      "lambda": BrokenLambda(), "sqs": FakeQueueAttrs()})
    run_id = call(ALICE, "POST", "runs", {"question": "How many orders were placed in 2010?"})[1]["run_id"]
    ddb.update_item(Key={"pk": f"RUN#{run_id}"}, UpdateExpression="SET #s = :s, used = :u, trace_id = :t",
                    ExpressionAttributeNames={"#s": "status"},
                    ExpressionAttributeValues={":s": "done", ":u": {"seconds": 12, "tokens": 900}, ":t": "abc123"})
    assert call(ALICE, "GET", "ops")[0] == 403
    code, body, _ = call(ADMIN, "GET", "ops")
    assert code == 200
    assert body["alarms"][0] == {"name": "runs-failed", "state": "ALARM", "reason": "1 failed",
                                 "since": "2027-01-01T00:00:00+00:00"}   # firing alarms first
    assert body["dead_letter"]["waiting"] == 2 and body["queue"]["in_flight"] == 1
    assert "PermissionError" in body["live"]["error"]                    # one view failed, the page didn't
    assert body["latest_eval"]["accuracy"] == 0.8 and body["latest_eval"]["misses"][0]["id"] == "q17"
    rows = body["runs"]["rows"]
    assert rows[0]["run_id"] == run_id and rows[0]["owner_email"] == "alice@example.com"
    assert "abc123" in rows[0]["trace_url"] and "$252Fanalyst-agents$252Fdev$252Fspans" in rows[0]["trace_url"]
    assert body["runs"]["stats"]["by_status"] == {"done": 1} and body["runs"]["stats"]["tokens"] == 900


def test_groups_claim_in_either_format():
    def is_admin(groups):
        return web.user({"requestContext": {"authorizer": {"claims": {"sub": "x", "cognito:groups": groups}}}})["admin"]
    assert is_admin("admins") and is_admin("[admins, other]") and is_admin(["admins"])
    assert not is_admin("") and not is_admin("[administrators]")
