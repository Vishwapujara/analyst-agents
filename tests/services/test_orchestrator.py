"""The orchestrator (4.3, 4.6-4.9): claims, duplicates, errors, checkpoints, cache."""

import json
from types import SimpleNamespace

import pytest

import agents.pipeline
from agents.model_layer.client import ModelError
from services import common, runs
from services.orchestrator import handler as orch
from tests.services.fakes import FakeS3


@pytest.fixture
def env(ddb, monkeypatch):
    s3, visibility = FakeS3(), []
    monkeypatch.setattr(orch, "clients", lambda: {"s3": s3})
    from mcp_servers.storage import store
    monkeypatch.setattr(store, "_s3", lambda: s3)          # reports go to S3 through the store (Phase 5)
    monkeypatch.delenv("STORAGE_URL", raising=False)
    monkeypatch.setattr(orch, "load_keys", lambda: ["groq"])
    monkeypatch.setattr(orch, "load_data", lambda: None)
    monkeypatch.setattr(orch, "models_used", lambda profile: {"analyst": "groq/x"})
    monkeypatch.setenv("REPORTS_BUCKET", "reports")
    monkeypatch.setenv("RELEASE", "abc123")
    monkeypatch.delenv("CHAOS_ENABLED", raising=False)
    ddb.put_item(Item={"pk": "RUN#r1", "run_id": "r1", "status": "queued", "question": "Q?"})
    return SimpleNamespace(table=ddb, s3=s3, visibility=visibility,
                           receipt=lambda seconds: visibility.append(seconds))


MSG = {"schema_version": 1, "run_id": "r1", "question": "Q?"}


def fake_answer(status="done", calls=None):
    def answer(question, *, profile, run_id, save, checkpoint, on_checkpoint, on_status):
        (calls if calls is not None else []).append(checkpoint)
        on_status(SimpleNamespace(stage="plan", message="planning"))
        if checkpoint is None:
            on_checkpoint("approved", {"plan": {}, "code": "x", "result": {"value": 1}, "notes": []})
        saved = save(run_id, {"report.md": "# Report"}) if status == "done" else None
        return SimpleNamespace(status=status, reason=None if status == "done" else "no data",
                               report=SimpleNamespace(sentence="It was 1.") if status == "done" else None,
                               saved=saved, used={"model_calls": 3}, resumed_from=None if checkpoint is None
                               else checkpoint["name"])
    return answer


def run_record():
    return common.from_dynamo(runs.get("r1"))


def test_a_run_is_answered_reported_and_cached(env, monkeypatch):
    monkeypatch.setattr(agents.pipeline, "answer", fake_answer())
    assert orch.process(dict(MSG), env.receipt) == "done"
    r = run_record()
    assert r["status"] == "done" and r["attempt"] == 1 and r["report_key"] == "reports/r1/report.md"
    assert r["release"] == "abc123" and r["checkpoint"]["name"] == "approved"
    assert "lease_shard" not in r
    assert env.s3.objects[("reports", "reports/r1/report.md")] == b"# Report"
    hit = env.table.get_item(Key=common.cache_key("  q? ")).get("Item")     # normalized
    assert hit["run_id"] == "r1" and hit["sentence"] == "It was 1."


def test_a_duplicate_message_is_processed_once(env, monkeypatch):
    calls = []
    monkeypatch.setattr(agents.pipeline, "answer", fake_answer(calls=calls))
    assert orch.process(dict(MSG), env.receipt) == "done"
    assert orch.process(dict(MSG), env.receipt) == "skipped:finished"
    assert len(calls) == 1


def test_a_message_for_a_run_in_progress_is_skipped(env, monkeypatch):
    runs.claim("r1")
    monkeypatch.setattr(agents.pipeline, "answer", lambda *a, **k: pytest.fail("ran twice"))
    assert orch.process(dict(MSG), env.receipt) == "skipped:leased"


def test_a_retried_run_resumes_from_its_checkpoint(env, monkeypatch):
    env.table.update_item(Key={"pk": "RUN#r1"}, UpdateExpression="SET checkpoint = :c",
                          ExpressionAttributeValues={":c": {"name": "approved", "data": {"plan": {}}}})
    calls = []
    monkeypatch.setattr(agents.pipeline, "answer", fake_answer(calls=calls))
    orch.process(dict(MSG), env.receipt)
    assert calls[0]["name"] == "approved" and run_record()["resumed_from"] == "approved"


def test_a_temporary_error_releases_the_run_and_delays_the_message(env, monkeypatch):
    def throttled(*a, **k):
        raise ModelError("HTTP 429: rate limited", retryable=True, status=429)
    monkeypatch.setattr(agents.pipeline, "answer", throttled)
    with pytest.raises(orch.TemporaryFailure):          # the message stays in the queue
        orch.process(dict(MSG), env.receipt)
    assert run_record()["status"] == "queued"
    assert 30 <= env.visibility[0] <= 60                # backoff with jitter: half to full of 60 s


def test_a_permanent_error_fails_the_run_and_lets_the_message_go(env, monkeypatch):
    def bug(*a, **k):
        raise KeyError("missing column")
    monkeypatch.setattr(agents.pipeline, "answer", bug)
    assert orch.process(dict(MSG), env.receipt) == "failed"
    r = run_record()
    assert r["status"] == "failed" and "KeyError" in r["reason"] and env.visibility == []


def test_the_third_temporary_error_fails_the_run(env, monkeypatch):
    def throttled(*a, **k):
        raise ModelError("timed out", retryable=True)
    monkeypatch.setattr(agents.pipeline, "answer", throttled)
    for _ in range(2):
        with pytest.raises(orch.TemporaryFailure):
            orch.process(dict(MSG), env.receipt)
    assert orch.process(dict(MSG), env.receipt) == "failed"
    assert "after 3 attempts" in run_record()["reason"]


def test_a_worker_that_lost_its_lease_stops_without_writing(env, monkeypatch):
    def slow(question, *, profile, run_id, save, checkpoint, on_checkpoint, on_status):
        runs.claim("r1", now=10**10)                      # meanwhile, another worker took over
        on_status(SimpleNamespace(stage="plan", message="planning"))
        pytest.fail("kept going after losing the lease")
    monkeypatch.setattr(agents.pipeline, "answer", slow)
    assert orch.process(dict(MSG), env.receipt) == "lost_lease"
    assert run_record()["attempt"] == 2                    # the new worker's run is untouched


@pytest.mark.parametrize("body", ["not json", json.dumps({"run_id": "r1"}), json.dumps([1, 2])])
def test_an_unreadable_message_is_poison_and_comes_back_fast(env, body, monkeypatch):
    seen = []
    monkeypatch.setattr(orch, "clients", lambda: {"sqs": SimpleNamespace(
        change_message_visibility=lambda **kw: seen.append(kw["VisibilityTimeout"]))})
    monkeypatch.setenv("QUEUE_URL", "q")
    with pytest.raises(orch.PoisonMessage):
        orch.handler({"Records": [{"body": body, "receiptHandle": "h"}]})
    assert seen == [orch.POISON_RETRY_S]


def test_tolerant_reader_ignores_new_fields_and_fills_old_ones():
    newer = orch.read_message(json.dumps({"schema_version": 2, "run_id": "r1", "question": "Q?",
                                          "priority": "high"}))
    older = orch.read_message(json.dumps({"run_id": "r1", "question": "Q?"}))
    assert newer["run_id"] == older["run_id"] == "r1" and older["schema_version"] == 1


def test_chaos_hooks_do_nothing_unless_enabled(env, monkeypatch):
    monkeypatch.setattr(agents.pipeline, "answer", fake_answer())
    msg = dict(MSG, chaos="crash_always")
    assert orch.process(msg, env.receipt) == "done"        # CHAOS_ENABLED isn't set: ignored


def test_a_requeued_message_still_gets_the_hook_from_the_run_record(env, monkeypatch):
    # found by break-it test b: the sweeper's message has no hook, so attempt 2 ran normally
    monkeypatch.setenv("CHAOS_ENABLED", "1")
    env.table.update_item(Key={"pk": "RUN#r1"}, UpdateExpression="SET chaos = :c",
                          ExpressionAttributeValues={":c": "crash_always"})
    crashed = []

    def fake_exit(code):
        crashed.append(code)
        raise SystemExit(code)
    monkeypatch.setattr(orch.os, "_exit", fake_exit)
    with pytest.raises(SystemExit):
        orch.process(dict(MSG, requeued=True), env.receipt)
    assert crashed == [1]


def test_report_files_stay_inside_the_runs_folder(env):
    from mcp_servers.storage.store import StorageError
    with pytest.raises(StorageError):
        orch.save_to_s3("../other", {"report.md": "x"})
    with pytest.raises(StorageError):
        orch.save_to_s3("r1", {"../../x.md": "x"})
