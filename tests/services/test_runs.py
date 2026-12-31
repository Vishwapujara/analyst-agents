"""The run record's rules (4.6, 4.6b, 4.6d, 4.7): claim, lease, fencing, requeue."""

import pytest

from services import runs
from services.runs import LostLease, NotClaimed


def queued(t, run_id="r1"):
    t.put_item(Item={"pk": f"RUN#{run_id}", "run_id": run_id, "status": "queued", "question": "q"})


def test_the_first_claim_wins_and_a_second_is_refused(ddb):
    queued(ddb)
    attempt, item = runs.claim("r1", now=1000)
    assert attempt == 1 and item["status"] == "running" and item["lease_expires_at"] == 1000 + runs.LEASE_S
    with pytest.raises(NotClaimed, match="leased"):     # a duplicate message, while the run is in progress
        runs.claim("r1", now=1001)


def test_a_finished_run_is_never_claimed_again(ddb):
    queued(ddb)
    a, _ = runs.claim("r1", now=1000)
    runs.finish("r1", a, "done", sentence="x")
    with pytest.raises(NotClaimed, match="finished"):
        runs.claim("r1", now=99999)
    item = runs.get("r1")
    assert "lease_shard" not in item and "lease_expires_at" not in item     # left the lease index


def test_an_expired_lease_can_be_taken_over_and_the_old_worker_is_fenced_out(ddb):
    queued(ddb)
    old, _ = runs.claim("r1", now=1000)
    new, _ = runs.claim("r1", now=1000 + runs.LEASE_S + 1)     # the old worker went silent
    assert (old, new) == (1, 2)
    with pytest.raises(LostLease):
        runs.write("r1", old, stage="analyze")      # the slow worker wakes up: its write is refused
    with pytest.raises(LostLease):
        runs.finish("r1", old, "done")
    runs.write("r1", new, stage="analyze")          # the new worker carries on
    assert runs.get("r1")["stage"] == "analyze"


def test_heartbeats_keep_the_lease_alive(ddb):
    queued(ddb)
    a, _ = runs.claim("r1", now=1000)
    runs.renew("r1", a, now=1100)
    with pytest.raises(NotClaimed, match="leased"):
        runs.claim("r1", now=1000 + runs.LEASE_S + 1)   # would have expired without the heartbeat


def test_a_temporary_error_releases_the_run_and_the_last_attempt_fails_it(ddb):
    queued(ddb)
    a, _ = runs.claim("r1", now=1000)
    assert runs.release("r1", a, "rate limited") is True
    assert runs.get("r1")["status"] == "queued"
    a, _ = runs.claim("r1", now=1001)
    runs.release("r1", a, "rate limited")
    a, _ = runs.claim("r1", now=1002)
    assert a == runs.MAX_ATTEMPTS
    assert runs.release("r1", a, "rate limited") is False
    item = runs.get("r1")
    assert item["status"] == "failed" and "after 3 attempts" in item["reason"]


def test_no_claim_after_the_attempts_run_out(ddb):
    ddb.put_item(Item={"pk": "RUN#r1", "run_id": "r1", "status": "running", "attempt": 3,
                       "lease_expires_at": 10, "lease_shard": "0", "version": 7})
    with pytest.raises(NotClaimed, match="exhausted"):
        runs.claim("r1", now=1000)
    assert runs.get("r1")["status"] == "failed"


def test_the_sweeper_finds_only_expired_leases_and_requeues_once(ddb):
    for rid in ("live", "dead"):
        queued(ddb, rid)
    runs.claim("live", now=1000)
    runs.claim("dead", now=500)
    queued(ddb, "waiting")                            # queued, no lease: not the sweeper's business
    assert runs.expired(now=700) == ["dead"]
    item = runs.get("dead")
    assert runs.requeue_if_unchanged(item, now=700) is True
    assert runs.get("dead")["status"] == "queued"
    assert runs.expired(now=701) == []                # the grace period: not requeued every minute
    assert runs.expired(now=700 + runs.REQUEUE_GRACE_S + 1) == ["dead"]   # its message was lost: again


def test_optimistic_locking_stops_a_stale_requeue(ddb):
    queued(ddb)
    runs.claim("r1", now=500)
    stale = runs.get("r1")
    runs.claim("r1", now=1000)                      # another worker got there first: version moved
    assert runs.requeue_if_unchanged(stale, now=1000) is False
    assert runs.get("r1")["status"] == "running"


def test_every_write_bumps_the_version(ddb):
    queued(ddb)
    a, item = runs.claim("r1", now=1000)
    v = int(item["version"])
    runs.write("r1", a, stage="plan")
    assert int(runs.get("r1")["version"]) == v + 1
