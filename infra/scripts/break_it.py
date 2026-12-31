"""Break it on purpose (step 4.11): failure tests against the real dev pipeline.

    AWS_PROFILE=analyst-dev uv run python infra/scripts/break_it.py dev

  cache  the same question twice: the second answer comes from the cache (4.9)
  a      the same message delivered twice: processed once
  b      a worker that crashes every time: retried, then failed after 3 attempts
  c      a queue whose visibility timeout is shorter than the function's: AWS
         refuses to connect it (that rule is why the sweeper exists)
  d      several questions at once on Groq's free tier: throttled, then recovered
         by backoff with jitter
  e      a poison message: after 3 receives it lands in the dead-letter queue
  f      a crash right after the Analyst's work was approved: the retry resumes
         from the checkpoint and pays only for the Writer

Tests b and f crash a worker with a test hook (`chaos` in the message), which the
dev orchestrator honors because CHAOS_ENABLED=1; prod never sets it. Results go
to runs/break-it-<time>.json.
"""

import json
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path

import boto3
import yaml

ROOT = Path(__file__).resolve().parents[2]
ENV = sys.argv[1] if len(sys.argv) > 1 else "dev"
if ENV == "prod":
    sys.exit("the break-it tests run in dev only")
OUT = json.loads(subprocess.run(["terraform", f"-chdir={ROOT}/infra/envs/{ENV}", "output", "-json"],
                                capture_output=True, text=True, check=True).stdout)
URL = OUT["api_url"]["value"]
PREFIX = f"analyst-agents-{ENV}"
ddb = boto3.resource("dynamodb").Table(OUT["runs_table"]["value"])
sqs, lam, logs = boto3.client("sqs"), boto3.client("lambda"), boto3.client("logs")
KEY = boto3.client("apigateway").get_api_key(apiKey=OUT["api_key_id"]["value"], includeValue=True)["value"]
QUEUE = sqs.get_queue_url(QueueName=f"{PREFIX}-runs")["QueueUrl"]
DLQ = OUT["dlq_url"]["value"]
QUESTIONS = {q["id"]: q["question"] for q in yaml.safe_load((ROOT / "evals/questions.yaml").read_text())["questions"]}
results: dict = {}
lock = threading.Lock()


def say(test: str, msg: str) -> None:
    with lock:
        print(f"[{datetime.now():%H:%M:%S}] {test:5} {msg}", flush=True)


def api(method: str, path: str = "", body: dict | None = None) -> dict:
    req = urllib.request.Request(URL + path, method=method, headers={"x-api-key": KEY},
                                 data=json.dumps(body).encode() if body else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def wait(run_id: str, test: str, timeout_s: int = 900) -> dict:
    # status straight from the table: polling through the API every 5 s used up the
    # key's daily quota (200) on the first full run, a 429 from our own usage plan
    last, start = None, time.time()
    while time.time() - start < timeout_s:
        s = record(run_id)
        s["finished"] = s.get("status") in ("done", "cant_answer", "failed")
        line = f"{s.get('status')} | {s.get('stage')} | {s.get('message', '')}"[:110]
        if line != last:
            say(test, f"{int(time.time() - start):4d}s {line}")
            last = line
        if s.get("finished"):
            return s
        time.sleep(5)
    return {"status": "timeout"}


def direct_run(question: str, chaos: str | None = None, copies: int = 1) -> str:
    """Create a run the way the API does (no cache), with a test hook on the record and in the message."""
    run_id = f"run-breakit-{uuid.uuid4().hex[:8]}"
    ddb.put_item(Item={"pk": f"RUN#{run_id}", "run_id": run_id, "question": question, "status": "queued",
                       "stage": "queued", "created_at": int(time.time()), "updated_at": int(time.time()),
                       "schema_version": 1, **({"chaos": chaos} if chaos else {})})
    body = json.dumps({"schema_version": 1, "run_id": run_id, "question": question, "chaos": chaos})
    for _ in range(copies):
        sqs.send_message(QueueUrl=QUEUE, MessageBody=body)
    return run_id


def events(run_id: str, fn: str = "orchestrator") -> list[dict]:
    out = []
    for page in logs.get_paginator("filter_log_events").paginate(
            logGroupName=f"/aws/lambda/{PREFIX}-{fn}", filterPattern=f'"{run_id}"',
            startTime=int((time.time() - 3600) * 1000)):
        for e in page["events"]:
            try:
                out.append(json.loads(e["message"]))
            except ValueError:
                pass
    return out


def record(run_id: str) -> dict:
    return json.loads(json.dumps(ddb.get_item(Key={"pk": f"RUN#{run_id}"}, ConsistentRead=True)["Item"],
                                 default=lambda d: int(d) if d == int(d) else float(d)))


def test_cache():
    q = QUESTIONS["q05"]
    t = time.time()
    first = api("POST", body={"question": q})
    done = wait(first["run_id"], "cache")
    first_s = round(time.time() - t, 1)
    t = time.time()
    again = api("POST", body={"question": q.lower() + "  "})
    results["cache"] = {"first": done.get("status"), "first_seconds": first_s,
                        "second": again.get("status"), "second_cached": again.get("cached", False),
                        "second_seconds": round(time.time() - t, 2), "pass": again.get("cached") is True}
    say("cache", json.dumps(results["cache"]))


def test_a_duplicate():
    run_id = direct_run(QUESTIONS["q03"], copies=2)
    s = wait(run_id, "a")
    time.sleep(10)
    ev = [e.get("event") for e in events(run_id)]
    r = record(run_id)
    results["a_duplicate"] = {"status": s.get("status"), "attempt": r.get("attempt"),
                              "claimed": ev.count("claimed"), "skipped": ev.count("skipped"),
                              "pass": s.get("status") == "done" and ev.count("claimed") == 1 and ev.count("skipped") == 1}
    say("a", json.dumps(results["a_duplicate"]))


def test_b_crash_always():
    run_id = direct_run(QUESTIONS["q17"], chaos="crash_always")
    s = wait(run_id, "b", timeout_s=1200)
    ev = [e.get("event") for e in events(run_id)] + [e.get("event") for e in events(run_id, "sweeper")]
    results["b_crash_always"] = {"status": s.get("status"), "reason": s.get("reason"),
                                 "crashes": ev.count("chaos_crash"), "requeued": ev.count("requeued"),
                                 "pass": s.get("status") == "failed" and ev.count("chaos_crash") == 3}
    say("b", json.dumps(results["b_crash_always"]))


def test_c_visibility_rule():
    """AWS must refuse to connect the orchestrator (720 s) to a queue whose visibility (60 s) is shorter.

    The role may read only the real queue, so without a grant AWS refuses for a
    different reason (missing permission) and the test would pass for the wrong
    reason (it did, on the first run). So: a temporary grant on the temporary
    queue, removed afterwards, and the refusal must name the visibility timeout.
    """
    iam = boto3.client("iam")
    role = lam.get_function_configuration(FunctionName=f"{PREFIX}-orchestrator")["Role"].split("/")[-1]
    url = sqs.create_queue(QueueName=f"{PREFIX}-breakit-short", Attributes={"VisibilityTimeout": "60"})["QueueUrl"]
    arn = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    iam.put_role_policy(RoleName=role, PolicyName="breakit-temporary", PolicyDocument=json.dumps({
        "Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Resource": arn, "Action": [
            "sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"]}]}))
    try:
        time.sleep(15)  # IAM changes take a few seconds to reach Lambda
        lam.create_event_source_mapping(EventSourceArn=arn, FunctionName=f"{PREFIX}-orchestrator", BatchSize=1,
                                        Enabled=False)
        results["c_visibility_rule"] = {"refused": False, "pass": False}
    except lam.exceptions.InvalidParameterValueException as e:
        about_visibility = "visibility timeout" in str(e).lower()
        results["c_visibility_rule"] = {"refused": True, "about_visibility": about_visibility,
                                        "error": str(e)[:300], "pass": about_visibility}
    finally:
        for m in lam.list_event_source_mappings(EventSourceArn=arn)["EventSourceMappings"]:
            lam.delete_event_source_mapping(UUID=m["UUID"])
        iam.delete_role_policy(RoleName=role, PolicyName="breakit-temporary")
        sqs.delete_queue(QueueUrl=url)
    say("c", json.dumps(results["c_visibility_rule"]))


def test_d_throttling():
    # straight onto the queue: through the API, questions asked earlier would come from the cache
    ids = {qid: direct_run(QUESTIONS[qid]) for qid in ("q17", "q20", "q11", "q03")}
    done = {}

    def one(qid, run_id):
        done[qid] = wait(run_id, f"d-{qid}")
    threads = [threading.Thread(target=one, args=x) for x in ids.items()]
    [t.start() for t in threads]
    [t.join() for t in threads]
    rows = {qid: {"status": done[qid].get("status"), "retries": record(rid).get("model_retries"),
                  "attempt": record(rid).get("attempt")} for qid, rid in ids.items()}
    results["d_throttling"] = {"runs": rows,
                               "retries_total": sum(r["retries"] or 0 for r in rows.values()),
                               "pass": all(r["status"] in ("done", "cant_answer") for r in rows.values())}
    say("d", json.dumps(results["d_throttling"]))


def test_e_poison():
    marker = f"poison-{uuid.uuid4().hex[:6]}"
    sqs.send_message(QueueUrl=QUEUE, MessageBody=f"not json {marker}")
    start, found = time.time(), None
    while time.time() - start < 300 and not found:
        for m in sqs.receive_message(QueueUrl=DLQ, MaxNumberOfMessages=10, WaitTimeSeconds=10,
                                     AttributeNames=["ApproximateReceiveCount"]).get("Messages", []):
            if marker in m["Body"]:
                found = m
                sqs.delete_message(QueueUrl=DLQ, ReceiptHandle=m["ReceiptHandle"])   # inspected: clean up
            else:
                sqs.change_message_visibility(QueueUrl=DLQ, ReceiptHandle=m["ReceiptHandle"], VisibilityTimeout=0)
    results["e_poison"] = {"in_dlq": bool(found), "seconds": round(time.time() - start),
                           "pass": bool(found)}
    say("e", json.dumps(results["e_poison"]))


def test_f_resume():
    normal = direct_run(QUESTIONS["q20"])
    crashed = direct_run(QUESTIONS["q20"], chaos="crash_after:approved")
    n = wait(normal, "f")
    s = wait(crashed, "f", timeout_s=1200)
    rn, rc = record(normal), record(crashed)
    results["f_resume"] = {
        "normal": {"status": n.get("status"), "model_calls": rn.get("used", {}).get("model_calls"),
                   "tokens": rn.get("used", {}).get("tokens")},
        "crashed_then_resumed": {"status": s.get("status"), "attempt": rc.get("attempt"),
                                 "resumed_from": rc.get("resumed_from"),
                                 "model_calls_on_retry": rc.get("used", {}).get("model_calls"),
                                 "tokens_on_retry": rc.get("used", {}).get("tokens")},
        "pass": s.get("status") == "done" and rc.get("resumed_from") == "approved" and rc.get("attempt") == 2}
    say("f", json.dumps(results["f_resume"]))


if __name__ == "__main__":
    which = sys.argv[2].split(",") if len(sys.argv) > 2 else ["c", "e", "a", "cache", "b", "f", "d"]
    tests = {"c": test_c_visibility_rule, "e": test_e_poison, "a": test_a_duplicate, "cache": test_cache,
             "b": test_b_crash_always, "f": test_f_resume, "d": test_d_throttling}
    started = time.time()
    quick = [w for w in which if w in ("c", "e", "a", "cache")]
    slow = [w for w in which if w in ("b", "f")]
    for w in quick:                       # one at a time: short, and they share the queue
        tests[w]()
    threads = [threading.Thread(target=tests[w]) for w in slow]   # the crash tests wait minutes: in parallel
    [t.start() for t in threads]
    [t.join() for t in threads]
    if "d" in which:
        tests["d"]()
    results["minutes"] = round((time.time() - started) / 60, 1)
    out = ROOT / "runs" / f"break-it-{datetime.now():%Y%m%d-%H%M%S}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2))
    print("\n" + "\n".join(f"{k:22} {'PASS' if v.get('pass') else 'FAIL'}" for k, v in results.items()
                           if isinstance(v, dict)))
    print(f"saved {out.relative_to(ROOT)}")
