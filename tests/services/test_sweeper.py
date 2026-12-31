"""The sweeper (4.6d): crashed runs back to the queue; give up after 3 attempts."""

import json
from types import SimpleNamespace

from services import runs
from services.sweeper import handler as sweeper


def setup(ddb, monkeypatch):
    sent = []
    monkeypatch.setattr(sweeper, "clients", lambda: {"sqs": SimpleNamespace(
        send_message=lambda QueueUrl, MessageBody: sent.append(json.loads(MessageBody)))})
    monkeypatch.setenv("QUEUE_URL", "q")
    return sent


def queued(ddb, run_id="r1"):
    ddb.put_item(Item={"pk": f"RUN#{run_id}", "run_id": run_id, "status": "queued", "question": "Q?"})


def test_a_crashed_worker_s_run_is_requeued(ddb, monkeypatch):
    sent = setup(ddb, monkeypatch)
    queued(ddb)
    runs.claim("r1", now=1000)                                  # then the worker crashes
    assert sweeper.sweep(now=1000 + runs.LEASE_S + 1)["requeued"] == 1
    assert sent == [{"schema_version": 1, "run_id": "r1", "question": "Q?", "requeued": True}]
    assert runs.get("r1")["status"] == "queued"
    assert sweeper.sweep(now=1000 + runs.LEASE_S + 61)["requeued"] == 0     # not again next minute
    attempt, _ = runs.claim("r1", now=1000 + runs.LEASE_S + 70)
    assert attempt == 2


def test_a_live_run_is_left_alone(ddb, monkeypatch):
    sent = setup(ddb, monkeypatch)
    queued(ddb)
    runs.claim("r1", now=1000)
    assert sweeper.sweep(now=1050) == {"requeued": 0, "failed": 0, "skipped": 0} and sent == []


def test_a_run_that_crashes_every_time_fails_after_three_attempts(ddb, monkeypatch):
    sent = setup(ddb, monkeypatch)
    queued(ddb)
    t = 1000
    for _ in range(runs.MAX_ATTEMPTS):
        runs.claim("r1", now=t)                                   # crash...
        t += runs.LEASE_S + 1
        sweeper.sweep(now=t)
        t += 1
    item = runs.get("r1")
    assert item["status"] == "failed" and "attempt 3 of 3" in item["reason"]
    assert len(sent) == runs.MAX_ATTEMPTS - 1
