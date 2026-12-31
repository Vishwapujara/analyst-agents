"""The sweeper function (step 4.6d), run every minute by an EventBridge schedule.

Lambda requires the queue's visibility timeout to be at least the function's
timeout (15 min here), so SQS alone would take 15 minutes to notice a crashed
worker. Instead every worker holds a 2-minute lease in DynamoDB and renews it
every minute; this sweeper finds leases that ran out (from the sparse index
active_leases) and sends the run a new message. A crashed run is picked up
again within ~2-3 minutes.

The new message can't cause double processing: the claim (services/runs.py)
lets only one worker hold the run, and a finished run is never claimed again.
Attempts are counted in the run record, because a new message starts SQS's own
receive count again; after MAX_ATTEMPTS the run is marked failed.
"""

import json

from services import runs
from services.common import SCHEMA_VERSION, TERMINAL, clients, env

MAX_REQUEUES = 3    # a requeued run whose message keeps getting lost: give up


def sweep(now: float | None = None) -> dict:
    counts = {"requeued": 0, "failed": 0, "skipped": 0}
    for run_id in runs.expired(now):
        item = runs.get(run_id)
        if not item or item.get("status") in TERMINAL:
            counts["skipped"] += 1
            continue
        if item.get("status") == "running" and int(item.get("attempt", 0)) >= runs.MAX_ATTEMPTS:
            ok = runs.fail_if_unchanged(item, f"the worker stopped responding on attempt {item['attempt']} "
                                              f"of {runs.MAX_ATTEMPTS}")
            counts["failed" if ok else "skipped"] += 1
            continue
        if int(item.get("requeues", 0)) >= MAX_REQUEUES:
            ok = runs.fail_if_unchanged(item, f"requeued {MAX_REQUEUES} times without being picked up")
            counts["failed" if ok else "skipped"] += 1
            continue
        # The record first, then the message: if the send fails, the grace period
        # runs out and the next sweep tries again
        if not runs.requeue_if_unchanged(item, now):
            counts["skipped"] += 1        # someone changed it since we read it (optimistic locking)
            continue
        clients()["sqs"].send_message(QueueUrl=env("QUEUE_URL"), MessageBody=json.dumps(
            {"schema_version": SCHEMA_VERSION, "run_id": run_id, "question": item["question"],
             "requeued": True}))
        print(json.dumps({"run_id": run_id, "event": "requeued", "attempt": int(item.get("attempt", 0)),
                          "requeues": int(item.get("requeues", 0)) + 1}))
        counts["requeued"] += 1
    if any(counts.values()):
        print(json.dumps({"event": "sweep", **counts}))
    return counts


def handler(event, context=None) -> dict:
    return sweep()
