"""The API function (4.2, 4.4, 4.5) with fake AWS clients."""

import json

import pytest

from services import common
from services.api import handler as api
from tests.services.fakes import FakeS3, FakeSQS, FakeTable


@pytest.fixture
def aws(monkeypatch):
    t, sqs, s3 = FakeTable(), FakeSQS(), FakeS3()
    monkeypatch.setattr(common, "table", lambda: t)
    monkeypatch.setattr(api, "table", lambda: t)
    fake = {"sqs": sqs, "s3": s3}
    monkeypatch.setattr(api, "clients", lambda: fake)
    for k, v in {"RUNS_TABLE": "runs", "QUEUE_URL": "https://queue", "REPORTS_BUCKET": "reports"}.items():
        monkeypatch.setenv(k, v)
    return t, sqs, s3


def post(question):
    return api.handler({"httpMethod": "POST", "resource": "/runs", "body": json.dumps({"question": question})})


def get(run_id):
    return api.handler({"httpMethod": "GET", "resource": "/runs/{id}", "pathParameters": {"id": run_id}})


def body(r):
    return json.loads(r["body"])


def test_submit_queues_the_run_and_returns_its_id(aws):
    t, sqs, _ = aws
    r = post("What was total revenue in the UK in 2011?")
    assert r["statusCode"] == 202
    run_id = body(r)["run_id"]
    assert t.items[f"RUN#{run_id}"]["status"] == "queued"
    msg = json.loads(sqs.sent[0])
    assert msg == {"schema_version": 1, "run_id": run_id, "question": "What was total revenue in the UK in 2011?"}


def test_clearly_unanswerable_question_is_answered_without_the_queue(aws):
    t, sqs, _ = aws
    r = post("What was our profit margin in 2011?")
    assert r["statusCode"] == 200 and body(r)["status"] == "cant_answer"
    assert sqs.sent == []
    assert t.items[f"RUN#{body(r)['run_id']}"]["status"] == "cant_answer"


def test_queue_failure_marks_the_run_failed_and_reports_an_error(aws, monkeypatch):
    t, _, s3 = aws
    monkeypatch.setattr(api, "clients", lambda: {"sqs": FakeSQS(fail=True), "s3": s3})
    r = post("What was total revenue in the UK in 2011?")
    assert r["statusCode"] == 503
    assert t.items[f"RUN#{body(r)['run_id']}"]["status"] == "failed"   # never "queued" forever


@pytest.mark.parametrize("raw", ["", "not json", json.dumps({"question": "  "}), json.dumps({"question": "x" * 501})])
def test_bad_requests_are_refused(aws, raw):
    r = api.handler({"httpMethod": "POST", "resource": "/runs", "body": raw})
    assert r["statusCode"] == 400


def test_status_of_a_queued_run(aws):
    run_id = body(post("What was total revenue in the UK in 2011?"))["run_id"]
    b = body(get(run_id))
    assert b["status"] == "queued" and b["finished"] is False and "report_url" not in b


def test_status_of_a_done_run_has_an_expiring_report_link(aws):
    t, _, _ = aws
    t.items["RUN#r1"] = {"pk": "RUN#r1", "run_id": "r1", "status": "done", "report_key": "reports/r1/report.md"}
    b = body(get("r1"))
    assert b["finished"] is True
    assert b["report_url"].startswith("https://reports.s3.amazonaws.com/reports/r1/report.md")
    assert b["report_url_expires_in_s"] == 3600


def test_unknown_run_and_unknown_route(aws):
    assert get("nope")["statusCode"] == 404
    assert api.handler({"httpMethod": "DELETE", "resource": "/runs"})["statusCode"] == 404


def test_the_same_question_again_is_answered_from_the_cache(aws, monkeypatch):
    t, sqs, _ = aws
    monkeypatch.setenv("RELEASE", "abc123")
    from services.common import cache_key
    t.items[cache_key("What was total revenue in the UK in 2011?")["pk"]] = {
        "pk": "x", "run_id": "r0", "sentence": "It was 1.", "report_key": "reports/r0/report.md",
        "expires_at": 10**12}
    r = post("what was total revenue in the UK  in 2011")          # case, spacing and '?' don't matter
    b = body(r)
    assert r["statusCode"] == 200 and b["cached"] is True and sqs.sent == []
    run = t.items[f"RUN#{b['run_id']}"]
    assert run["status"] == "done" and run["cached_from"] == "r0" and run["report_key"] == "reports/r0/report.md"


def test_a_new_release_misses_the_cache(aws, monkeypatch):
    t, sqs, _ = aws
    from services.common import cache_key
    monkeypatch.setenv("RELEASE", "old")
    t.items[cache_key("What was total revenue in the UK in 2011?")["pk"]] = {"pk": "x", "run_id": "r0",
                                                                           "expires_at": 10**12}
    monkeypatch.setenv("RELEASE", "new")
    assert body(post("What was total revenue in the UK in 2011?"))["status"] == "queued"
