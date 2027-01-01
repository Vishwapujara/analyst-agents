"""A canary release of the orchestrator (Phase 7, step 7.6).

    uv run python infra/scripts/canary.py dev [--wait 300] [--weight 0.1]

The queue triggers the orchestrator's `live` alias. `terraform apply` publishes a
new version but leaves the alias alone; this script moves it, the way CodeDeploy
does for Lambda (AWS's free plan doesn't include CodeDeploy):

  1. before any traffic: invoke the NEW version directly with one real test run
     (a fake queue event). It must end "done". If not: stop, the alias never moved.
  2. shift `weight` of the runs to it (alias routing: 90% old, 10% new)
  3. watch the canary alarm (errors through the alias, >= 2 a minute) for `wait` s
  4. alarm → roll back: the alias goes back to the old version alone
     no alarm → promote: the alias points at the new version alone

Exit code 0 = promoted (or nothing to release), 1 = rolled back. CI stops there.
"""

import argparse
import json
import sys
import time
import uuid

import boto3

CHECK_QUESTION = "How many orders were placed in 2010?"


def versions(lam, fn: str) -> tuple[str, str]:
    """(the version the alias serves now, the newest published version)."""
    current = lam.get_alias(FunctionName=fn, Name="live")["FunctionVersion"]
    published = [v["Version"] for p in lam.get_paginator("list_versions_by_function").paginate(FunctionName=fn)
                 for v in p["Versions"] if v["Version"] != "$LATEST"]
    return current, max(published, key=int)


def set_alias(lam, fn: str, version: str, canary: str | None = None, weight: float = 0.0) -> None:
    lam.update_alias(FunctionName=fn, Name="live", FunctionVersion=version,
                     RoutingConfig={"AdditionalVersionWeights": {canary: weight} if canary else {}})


def pre_traffic_check(lam, ddb, fn: str, version: str, prefix: str) -> tuple[bool, str]:
    """One real run on the new version only, before it gets any real traffic."""
    run_id = f"run-canary-{uuid.uuid4().hex[:8]}"
    now = int(time.time())
    ddb.put_item(Item={"pk": f"RUN#{run_id}", "run_id": run_id, "question": CHECK_QUESTION, "status": "queued",
                       "stage": "queued", "created_at": now, "updated_at": now, "schema_version": 1})
    event = {"Records": [{"body": json.dumps({"schema_version": 1, "run_id": run_id, "question": CHECK_QUESTION}),
                          "attributes": {}}]}
    r = lam.invoke(FunctionName=fn, Qualifier=version, Payload=json.dumps(event).encode())
    if r.get("FunctionError"):
        return False, f"version {version} raised: {r['Payload'].read()[:300]!r}"
    item = ddb.get_item(Key={"pk": f"RUN#{run_id}"}, ConsistentRead=True)["Item"]
    ok = item.get("status") == "done"
    return ok, f"check run {run_id}: {item.get('status')} {item.get('answer') or item.get('sentence') or item.get('reason') or ''}"[:300]


def alarm_fired(cw, name: str) -> bool:
    return cw.describe_alarms(AlarmNames=[name])["MetricAlarms"][0]["StateValue"] == "ALARM"


def release(env: str, wait: int, weight: float, lam=None, cw=None, ddb=None, sleep=time.sleep) -> int:
    from botocore.config import Config
    prefix = f"analyst-agents-{env}"
    fn = f"{prefix}-orchestrator"
    lam = lam or boto3.client("lambda", config=Config(read_timeout=900, retries={"max_attempts": 1}))
    cw = cw or boto3.client("cloudwatch")
    ddb = ddb or boto3.resource("dynamodb").Table(f"{prefix}-runs")
    say = lambda *a: print(f"[{time.strftime('%H:%M:%S')}] canary:", *a, flush=True)  # noqa: E731

    old, new = versions(lam, fn)
    if old == new:
        say(f"live already serves version {new}: nothing to release")
        return 0
    say(f"releasing version {new} (live serves {old})")
    ok, why = pre_traffic_check(lam, ddb, fn, new, prefix)
    say("pre-traffic check:", "passed" if ok else "FAILED", "-", why)
    if not ok:
        say(f"rolled back before any traffic: live stays on {old}")
        return 1
    set_alias(lam, fn, old, canary=new, weight=weight)
    say(f"{weight:.0%} of runs go to {new} for {wait} s")
    alarm = f"{fn}-canary-errors"
    for _ in range(max(1, wait // 15)):
        sleep(15)
        if alarm_fired(cw, alarm):
            set_alias(lam, fn, old)
            say(f"ALARM {alarm}: rolled back, live serves {old} only")
            return 1
    set_alias(lam, fn, new)
    say(f"promoted: live serves {new}")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("env")
    p.add_argument("--wait", type=int, default=300)
    p.add_argument("--weight", type=float, default=0.1)
    a = p.parse_args()
    sys.exit(release(a.env, a.wait, a.weight))
