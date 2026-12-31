"""Release in the middle of runs (Phase 7, step 7.8).

    uv run python infra/scripts/midrun_release.py dev promote    # start runs, release the new version mid-run
    uv run python infra/scripts/midrun_release.py dev rollback   # start runs, roll back mid-run

Before `promote`: deploy (infra/scripts/deploy.sh dev) so a newer orchestrator
version is published while `live` still serves the old one. The script starts 4
runs straight on the queue, waits until some are running, then moves the alias
(canary.py's way: check the new version, 50%, then all; or straight back), and
waits for every run. Pass: every run ends done. It also says which version
served each run (from the Lambda log stream name, "[<version>]").
"""

import json
import re
import sys
import threading
import time
import uuid
from pathlib import Path

import boto3

sys.path.insert(0, str(Path(__file__).parent))
import canary  # noqa: E402

ENV, ACTION = sys.argv[1], sys.argv[2]
if ENV == "prod":
    sys.exit("dev only")
PREFIX = f"analyst-agents-{ENV}"
FN = f"{PREFIX}-orchestrator"
QUESTIONS = ["How many orders were placed in 2010?", "What was total revenue in the UK in 2011?",
             "How many customers placed an order in 2011?", "How many orders were placed in 2011?"]
ddb, sqs, lam, logs = (boto3.resource("dynamodb").Table(f"{PREFIX}-runs"), boto3.client("sqs"),
                       boto3.client("lambda"), boto3.client("logs"))


def start(question: str) -> str:
    run_id, now = f"run-midrun-{uuid.uuid4().hex[:8]}", int(time.time())
    ddb.put_item(Item={"pk": f"RUN#{run_id}", "run_id": run_id, "question": question, "status": "queued",
                       "stage": "queued", "created_at": now, "updated_at": now, "schema_version": 1})
    sqs.send_message(QueueUrl=sqs.get_queue_url(QueueName=f"{PREFIX}-runs")["QueueUrl"],
                     MessageBody=json.dumps({"schema_version": 1, "run_id": run_id, "question": question}))
    return run_id


def status(run_id: str) -> dict:
    return ddb.get_item(Key={"pk": f"RUN#{run_id}"}, ConsistentRead=True)["Item"]


def served_by(run_id: str, since_ms: int) -> list[str]:
    out = []
    for e in logs.filter_log_events(logGroupName=f"/aws/lambda/{FN}", filterPattern=f'"{run_id}" "claimed"',
                                    startTime=since_ms).get("events", []):
        m = re.search(r"\[(\w+)\]", e["logStreamName"])
        out.append(m.group(1) if m else "?")
    return out


def main() -> int:
    old, new = canary.versions(lam, FN)
    since = int(time.time() * 1000) - 5000
    if ACTION == "promote" and old == new:
        sys.exit("no newer version: run infra/scripts/deploy.sh dev first")
    target = old if ACTION == "promote" else str(int(old) - 1)
    print(f"live serves {old}; newest {new}; action {ACTION}")
    if ACTION == "rollback":
        # roll back mid-run to the version before the live one
        print(f"will roll back to {target}")
    ids = [start(q) for q in QUESTIONS]
    t = time.time()
    while time.time() - t < 120 and sum(status(i)["status"] == "running" for i in ids) < 2:
        time.sleep(2)
    running = sum(status(i)["status"] == "running" for i in ids)
    print(f"{running} runs in progress: {ACTION} now")
    if ACTION == "promote":
        threading.Thread(target=lambda: canary.release(ENV, wait=30, weight=0.5), daemon=True).start()
    else:
        canary.set_alias(lam, FN, target)
        print(f"live serves {target} only")
    t = time.time()
    while time.time() - t < 600 and not all(status(i)["status"] in ("done", "failed", "cant_answer") for i in ids):
        time.sleep(5)
    time.sleep(20)
    rows = [{"run_id": i, "status": status(i)["status"], "attempt": int(status(i).get("attempt", 0)),
             "served_by": served_by(i, since), "sentence": str(status(i).get("sentence"))[:70]} for i in ids]
    for r in rows:
        print(json.dumps(r))
    ok = all(r["status"] == "done" for r in rows)
    out = Path(f"runs/midrun-{ACTION}-{time.strftime('%Y%m%d-%H%M%S')}.json")
    out.write_text(json.dumps({"action": ACTION, "old": old, "new": new, "rows": rows, "pass": ok}, indent=2))
    print("PASS" if ok else "FAIL", "saved", out)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
