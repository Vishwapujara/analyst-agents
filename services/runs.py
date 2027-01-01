"""The run record's rules (Phase 4 Part B): who may work on a run, and which
changes are allowed. Every write is a DynamoDB conditional write, so the rules
hold even with two workers, a crashed worker and a duplicate message at once.

State machine (4.7): only these transitions exist.

    queued ──claim──► running ──finish──► done | cant_answer | failed
      ▲                  │
      └──── release ─────┤  a temporary error (throttling, timeout): try again later
      └──── requeue ─────┘  the sweeper: the worker's lease expired (it crashed)
    queued/running ──► failed   after MAX_ATTEMPTS attempts

Claim + lease (4.6, 4.6d): a worker claims a run with a conditional write that
only succeeds if the run is queued, or running with an EXPIRED lease. The claim
sets lease_expires_at = now + LEASE_S and increments `attempt`. The worker renews
the lease every HEARTBEAT_S; if it crashes, the lease runs out and the sweeper
requeues the run.

Fencing token (4.6d): `attempt` is the token. Every write the worker makes
requires `attempt = <its own attempt>`, so a slow worker whose lease was taken
over can't overwrite the new worker's progress: its writes fail (LostLease) and
it stops.

Optimistic locking (4.7): every write increments `version`; the sweeper reads a
record, then writes only if the version is still the one it read.

The sparse index (ADR-20): `lease_shard` is set only while a run holds (or waits
to regain) a lease, so the index `active_leases` holds just those runs.

At-least-once delivery + idempotent processing = effectively exactly once: SQS
may deliver a message twice, but only one worker can hold a run's lease, and a
finished run is never processed again.
"""

import time
from dataclasses import dataclass

from services import common
from services.common import TERMINAL, run_key, to_dynamo

LEASE_S = 120               # a crashed worker's run is noticed within ~2-3 min
HEARTBEAT_S = 60            # renew at half the lease: one late heartbeat still arrives in time
MAX_ATTEMPTS = 3            # NFR-10
REQUEUE_GRACE_S = 300       # after a requeue, wait this long before requeueing again
SHARD = "0"                 # one index partition: fine for a few runs at once (8.6 revisits)


class LostLease(Exception):
    """This worker's lease was taken over (or the run was finished elsewhere): stop."""


@dataclass
class NotClaimed(Exception):
    why: str                # missing | finished | leased | exhausted

    def __str__(self) -> str:
        return self.why


def _is_conditional_failure(e: Exception) -> bool:
    return type(e).__name__ == "ConditionalCheckFailedException" or \
        getattr(e, "response", {}).get("Error", {}).get("Code") == "ConditionalCheckFailedException"


def get(run_id: str) -> dict | None:
    return common.table().get_item(Key=run_key(run_id), ConsistentRead=True).get("Item")


def _update(run_id: str, set_: dict, condition: str, values: dict | None = None,
            remove: tuple[str, ...] = (), counters: tuple[str, ...] = (), return_new: bool = False):
    """One conditional update: SET fields, add 1 to each counter, REMOVE fields;
    `version` and `updated_at` change on every write."""
    set_ = {**set_, "updated_at": int(time.time())}
    clauses = [f"#{k} = :{k}" for k in set_]
    clauses += [f"#{k} = if_not_exists(#{k}, :zero) + :one" for k in (*counters, "version")]
    expr = "SET " + ", ".join(clauses)
    if remove:
        expr += " REMOVE " + ", ".join(f"#{k}" for k in remove)
    text = expr + " " + condition
    names = {f"#{k}": k for k in (*set_, *counters, *remove, "version", "status", "attempt")}
    vals = {f":{k}": to_dynamo(v) for k, v in set_.items()} | {":one": 1, ":zero": 0}
    vals |= {k: to_dynamo(v) for k, v in (values or {}).items()}
    kwargs = dict(Key=run_key(run_id), UpdateExpression=expr, ConditionExpression=condition,
                  ExpressionAttributeNames={k: v for k, v in names.items() if k in text},
                  ExpressionAttributeValues={k: v for k, v in vals.items() if k in text})
    if return_new:
        kwargs["ReturnValues"] = "ALL_NEW"
    return common.table().update_item(**kwargs)


def claim(run_id: str, now: float | None = None) -> tuple[int, dict]:
    """Take the run: returns (attempt, record). Raises NotClaimed with the reason."""
    now = int(now if now is not None else time.time())
    try:
        r = _update(run_id,
                    {"status": "running", "stage": "starting", "message": "starting",
                     "lease_expires_at": now + LEASE_S, "lease_shard": SHARD},
                    condition="attribute_exists(pk) AND (#status = :queued OR "
                              "(#status = :running AND lease_expires_at < :now)) AND "
                              "(attribute_not_exists(#attempt) OR #attempt < :max)",
                    values={":queued": "queued", ":running": "running", ":now": now, ":max": MAX_ATTEMPTS},
                    counters=("attempt",), return_new=True)
    except Exception as e:
        if not _is_conditional_failure(e):
            raise
        item = get(run_id)
        if item is None:
            raise NotClaimed("missing") from None
        if item.get("status") in TERMINAL:
            raise NotClaimed("finished") from None
        if int(item.get("attempt", 0)) >= MAX_ATTEMPTS:
            fail_if_unchanged(item, f"gave up after {MAX_ATTEMPTS} attempts")
            raise NotClaimed("exhausted") from None
        raise NotClaimed("leased") from None       # another worker holds a live lease
    item = r["Attributes"]
    return int(item["attempt"]), item


def write(run_id: str, attempt: int, **fields) -> None:
    """A fenced write by the worker holding the lease: fails if it lost the lease."""
    try:
        _update(run_id, fields, condition="#attempt = :mine AND #status = :running",
                values={":mine": attempt, ":running": "running"})
    except Exception as e:
        if _is_conditional_failure(e):
            raise LostLease(run_id) from None
        raise


def renew(run_id: str, attempt: int, now: float | None = None) -> None:
    """The heartbeat: push the lease out again."""
    now = int(now if now is not None else time.time())
    write(run_id, attempt, lease_expires_at=now + LEASE_S)


def finish(run_id: str, attempt: int, status: str, **fields) -> None:
    """End the run (done | cant_answer | failed) and leave the lease index."""
    assert status in TERMINAL, status
    try:
        _update(run_id, {"status": status, "stage": status, **fields},
                condition="#attempt = :mine AND #status = :running",
                values={":mine": attempt, ":running": "running"},
                remove=("lease_shard", "lease_expires_at"))
    except Exception as e:
        if _is_conditional_failure(e):
            raise LostLease(run_id) from None
        raise


def release(run_id: str, attempt: int, reason: str) -> bool:
    """A temporary error: give the run back to the queue. Returns False (and fails
    the run) when no attempts are left."""
    if attempt >= MAX_ATTEMPTS:
        finish(run_id, attempt, "failed", reason=f"{reason} (after {attempt} attempts)")
        return False
    try:
        _update(run_id, {"status": "queued", "stage": "queued", "message": f"will retry: {reason}"},
                condition="#attempt = :mine AND #status = :running",
                values={":mine": attempt, ":running": "running"},
                remove=("lease_shard", "lease_expires_at"))
    except Exception as e:
        if _is_conditional_failure(e):
            raise LostLease(run_id) from None
        raise
    return True


def fail_if_unchanged(item: dict, reason: str) -> bool:
    """Optimistic locking: fail the run only if nobody changed it since `item` was read."""
    try:
        _update(item["run_id"], {"status": "failed", "stage": "failed", "reason": reason},
                condition="#version = :v AND NOT #status IN (:done, :cant, :failed)",
                values={":v": int(item.get("version", 0)), ":done": "done", ":cant": "cant_answer",
                        ":failed": "failed"},
                remove=("lease_shard", "lease_expires_at"))
        return True
    except Exception as e:
        if _is_conditional_failure(e):
            return False
        raise


def expired(now: float | None = None) -> list[str]:
    """Run IDs whose lease (or requeue grace) has run out, from the sparse index."""
    now = int(now if now is not None else time.time())
    keys, start = [], None
    while True:
        kw = dict(IndexName="active_leases",
                  KeyConditionExpression="lease_shard = :s AND lease_expires_at < :now",
                  ExpressionAttributeValues={":s": SHARD, ":now": now})
        if start:
            kw["ExclusiveStartKey"] = start
        page = common.table().query(**kw)
        keys += [k["pk"].removeprefix("RUN#") for k in page.get("Items", [])]
        start = page.get("LastEvaluatedKey")
        if not start:
            return keys


def requeue_if_unchanged(item: dict, now: float | None = None) -> bool:
    """The sweeper's move: a crashed worker's run goes back to queued, keeping a
    lease_expires_at in the future (the grace period) so it isn't requeued again
    every minute while its new message waits."""
    now = int(now if now is not None else time.time())
    try:
        _update(item["run_id"], {"status": "queued", "stage": "queued",
                                 "message": "requeued: the previous worker stopped responding",
                                 "lease_expires_at": now + REQUEUE_GRACE_S, "lease_shard": SHARD,
                                 "requeues": int(item.get("requeues", 0)) + 1},
                condition="#version = :v AND lease_expires_at < :now",
                values={":v": int(item.get("version", 0)), ":now": now})
        return True
    except Exception as e:
        if _is_conditional_failure(e):
            return False
        raise
