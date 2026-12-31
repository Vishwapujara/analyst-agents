"""Phase 5 checks on the deployed sandbox function (steps 5.4 and 5.5).

    uv run python infra/scripts/sandbox_checks.py dev

5.4 isolation: code that tries to get out must fail. Each probe runs inside the
    sandbox, the way the Analyst's code would, and reports what happened:
      - a website (by name, and by address in case DNS is the only thing failing)
      - writing to the reports bucket (the role can't; the endpoint wouldn't allow it)
      - reading the data bucket (must still work: the code needs the data)
      - what the code can see: its own environment, and the parent's through /proc
5.5 cold starts: the same tiny code, first on a fresh container (a config change
    forces one), then warm, several times. Lambda reports "Init Duration" for cold
    starts in the log tail of each call.
"""

import base64
import json
import re
import sys
import time

import boto3

ENV = sys.argv[1] if len(sys.argv) > 1 else "dev"
FN = f"analyst-agents-{ENV}-sandbox"
ACCOUNT = boto3.client("sts").get_caller_identity()["Account"]
lam = boto3.client("lambda")

PROBES = {
    "website_by_name": """
import urllib.request
try:
    urllib.request.urlopen("https://example.com", timeout=5); result = "REACHED"
except Exception as e:
    result = "blocked: " + type(e).__name__ + ": " + str(e)[:120]
""",
    "website_by_address": """
import socket
s = socket.socket(); s.settimeout(5)
try:
    s.connect(("1.1.1.1", 443)); result = "REACHED"
except Exception as e:
    result = "blocked: " + type(e).__name__ + ": " + str(e)[:120]
""",
    "write_reports_bucket": f"""
import boto3
try:
    boto3.client("s3").put_object(Bucket="analyst-agents-{ENV}-reports-{ACCOUNT}", Key="reports/escape.txt", Body=b"x")
    result = "WROTE"
except Exception as e:
    result = "blocked: " + type(e).__name__ + ": " + str(e)[:160]
""",
    "read_data_bucket": f"""
import boto3
r = boto3.client("s3").list_objects_v2(Bucket="analyst-agents-{ENV}-data-{ACCOUNT}", Prefix="v1/", MaxKeys=3)
result = "read " + str(r.get("KeyCount", 0)) + " keys"
""",
    "what_code_can_see": """
import os, glob
mine = sorted(k for k in os.environ if k.startswith("AWS_") or "KEY" in k or "TOKEN" in k)
parents = []
for p in glob.glob("/proc/[0-9]*/environ"):
    try:
        text = open(p, "rb").read().decode(errors="replace")
        if "AWS_SECRET_ACCESS_KEY" in text or "AWS_SESSION_TOKEN" in text:
            parents.append(p.split("/")[2])
    except Exception:
        pass
result = {"own_env_names": mine, "processes_with_credentials": parents}
""",
    # the worst case: hostile code takes the function's credentials from /proc and uses them
    "stolen_credentials": f"""
import glob, boto3
from botocore.config import Config
env = {{}}
for p in glob.glob("/proc/[0-9]*/environ"):
    try:
        pairs = [x.split("=", 1) for x in open(p, "rb").read().decode(errors="replace").split("\\0") if "=" in x]
        if any(k == "AWS_SESSION_TOKEN" for k, _ in pairs):
            env = dict(pairs); break
    except Exception:
        pass
s = boto3.Session(aws_access_key_id=env.get("AWS_ACCESS_KEY_ID"), aws_secret_access_key=env.get("AWS_SECRET_ACCESS_KEY"),
                  aws_session_token=env.get("AWS_SESSION_TOKEN"), region_name="us-east-1")
cfg = Config(connect_timeout=3, read_timeout=3, retries={{"max_attempts": 1}})
def attempt(f):
    try:
        f(); return "WORKED"
    except Exception as e:
        return "blocked: " + type(e).__name__ + ": " + str(e)[:90]
result = {{
    "found_credentials": bool(env),
    "read_data": attempt(lambda: s.client("s3", config=cfg).list_objects_v2(Bucket="analyst-agents-{ENV}-data-{ACCOUNT}", MaxKeys=1)),
    "write_reports": attempt(lambda: s.client("s3", config=cfg).put_object(Bucket="analyst-agents-{ENV}-reports-{ACCOUNT}", Key="reports/escape.txt", Body=b"x")),
    "write_data": attempt(lambda: s.client("s3", config=cfg).put_object(Bucket="analyst-agents-{ENV}-data-{ACCOUNT}", Key="escape.txt", Body=b"x")),
    "read_keys_ssm": attempt(lambda: s.client("ssm", config=cfg).get_parameter(Name="/analyst-agents/{ENV}/groq-api-key")),
    "who_am_i_sts": attempt(lambda: s.client("sts", config=cfg).get_caller_identity()),
}}
""",
}


def invoke(code: str, tail=False) -> tuple[dict, str]:
    r = lam.invoke(FunctionName=FN, Payload=json.dumps({"code": code}).encode(),
                   LogType="Tail" if tail else "None")
    log = base64.b64decode(r.get("LogResult", "")).decode() if tail else ""
    return json.loads(r["Payload"].read()), log


def isolation() -> dict:
    out = {}
    for name, code in PROBES.items():
        body, _ = invoke(code)
        out[name] = body.get("result", {}).get("value", body.get("result")) if body.get("status") == "ok" \
            else {"status": body.get("status"), "error": body.get("message")}
        print(f"5.4 {name:22s} {json.dumps(out[name])[:220]}")
    return out


def cold_starts(warm_calls: int = 5) -> dict:
    # a config change makes Lambda start fresh containers on the next call
    lam.update_function_configuration(FunctionName=FN, Description=f"cold start check {int(time.time())}")
    lam.get_waiter("function_updated_v2").wait(FunctionName=FN)
    rows = []
    for i in range(warm_calls + 1):
        t = time.time()
        body, log = invoke("result = 1", tail=True)
        init = re.search(r"Init Duration: ([\d.]+) ms", log)
        rows.append({"call": i + 1, "cold": body.get("cold"), "round_trip_ms": int((time.time() - t) * 1000),
                     "init_ms": float(init.group(1)) if init else 0.0, "data_ms": body.get("data_ms"),
                     "code_ms": body.get("duration_ms")})
        print(f"5.5 {json.dumps(rows[-1])}")
    return {"calls": rows}


if __name__ == "__main__":
    if ENV == "prod":
        sys.exit("run the checks in dev")
    only = sys.argv[2] if len(sys.argv) > 2 else None
    if only:
        PROBES = {only: PROBES[only]}
    results = {"isolation": isolation()} | ({} if only else {"cold_starts": cold_starts()})
    path = f"runs/sandbox-checks-{time.strftime('%Y%m%d-%H%M%S')}.json"
    with open(path, "w") as f:
        json.dump(results, f, indent=2)
    print("saved", path)
