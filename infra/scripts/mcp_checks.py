"""Phase 5 checks on the cloud MCP servers (steps 5.1 and 5.3).

    uv run python infra/scripts/mcp_checks.py dev

5.1 only signed requests get in: the same tool call without a signature must
    be refused (403); signed with our role it works.
5.3 one real question, then its trace ID (saved on the run) must appear in the
    logs of the sandbox, the catalog server and the storage server.
"""

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import boto3

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from mcp_servers.remote import call_tool  # noqa: E402

ENV = sys.argv[1] if len(sys.argv) > 1 else "dev"
if ENV == "prod":
    sys.exit("run the checks in dev")
OUT = json.loads(subprocess.run(["terraform", f"-chdir={ROOT}/infra/envs/{ENV}", "output", "-json"],
                                capture_output=True, text=True, check=True).stdout)
URLS = OUT["mcp_urls"]["value"]
PREFIX = f"analyst-agents-{ENV}"
logs = boto3.client("logs")
results = {}


def unsigned(url: str) -> int:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": "search_catalog", "arguments": {"query": "revenue"}}}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/mcp", data=body, method="POST",
                                 headers={"Content-Type": "application/json",
                                          "Accept": "application/json, text/event-stream"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def check_auth():
    code = unsigned(URLS["catalog"])
    t = time.time()
    hits = call_tool(URLS["catalog"], "search_catalog", {"query": "customer spend", "limit": 1})["hits"]
    results["auth"] = {"unsigned_status": code, "signed_top_hit": hits[0]["name"] if hits else None,
                       "signed_ms": int((time.time() - t) * 1000), "pass": code == 403 and bool(hits)}
    print("5.1", json.dumps(results["auth"]))


def find(fn: str, text: str, since_ms: int) -> int:
    n = 0
    for page in logs.get_paginator("filter_log_events").paginate(
            logGroupName=f"/aws/lambda/{PREFIX}-{fn}", filterPattern=f'"{text}"', startTime=since_ms):
        n += len(page["events"])
    return n


def check_trace():
    ddb = boto3.resource("dynamodb").Table(f"{PREFIX}-runs")
    sqs = boto3.client("sqs")
    q = "What was total revenue in the UK in 2011?"
    run_id = f"run-p5b-{uuid.uuid4().hex[:8]}"
    since = int((time.time() - 5) * 1000)
    ddb.put_item(Item={"pk": f"RUN#{run_id}", "run_id": run_id, "question": q, "status": "queued",
                       "stage": "queued", "created_at": int(time.time()), "updated_at": int(time.time()),
                       "schema_version": 1})
    sqs.send_message(QueueUrl=sqs.get_queue_url(QueueName=f"{PREFIX}-runs")["QueueUrl"],
                     MessageBody=json.dumps({"schema_version": 1, "run_id": run_id, "question": q}))
    t = time.time()
    while time.time() - t < 300:
        r = ddb.get_item(Key={"pk": f"RUN#{run_id}"}, ConsistentRead=True)["Item"]
        if r["status"] in ("done", "failed", "cant_answer"):
            break
        time.sleep(4)
    tid = r.get("trace_id")
    time.sleep(15)                                  # logs reach CloudWatch a few seconds late
    seen = {fn: find(fn, tid, since) if tid else 0 for fn in ("sandbox", "catalog", "storage")}
    results["trace"] = {"run_id": run_id, "status": r["status"], "seconds": int(time.time() - t) - 15,
                        "sentence": (r.get("answer") or r.get("sentence")), "report_key": r.get("report_key"), "trace_id": tid,
                        "log_lines_with_trace": seen,
                        "pass": r["status"] == "done" and bool(tid) and all(seen.values())}
    print("5.3", json.dumps(results["trace"]))


if __name__ == "__main__":
    check_auth()
    check_trace()
    path = ROOT / f"runs/mcp-checks-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(results, indent=2))
    print("\n".join(f"{k:8s} {'PASS' if v['pass'] else 'FAIL'}" for k, v in results.items()))
    print("saved", path.relative_to(ROOT))
