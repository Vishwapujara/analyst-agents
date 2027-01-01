"""The web app's routes (Phase 9), under /web, behind API Gateway's Cognito authorizer.

    GET  /web/runs               the signed-in user's runs, newest first
    POST /web/runs               ask a question: as POST /runs, plus the owner and a daily limit
    GET  /web/runs/{id}          one run: status, answer, time breakdown, models, tokens
    GET  /web/runs/{id}/report   the report (markdown) and short-lived links to its files (the chart)
    GET  /web/catalog            what can be asked: the data, the definitions, what's out of scope, examples
    GET  /web/ops                admins only: alarms, queues, the live release, the latest
                                 evaluation, and every run of the last day with its outcome

API Gateway has already checked the user's ID token when this code runs; the
claims (user ID, email, groups) come in the event. A user sees only their own
runs: someone else's run ID gets "not found", the same as a run that doesn't
exist, so IDs can't be probed. Admins (the Cognito group "admins") see all.
"""

import json
import os
import re
import time
from datetime import datetime, timezone
from functools import cache

from services import common
from services.common import TERMINAL, clients, env, from_dynamo, run_key, table

RECENT = 30                 # runs in a user's history
OPS_RUNS = 100              # runs on the Ops page
EVAL_LOOKBACK_S = 3 * 86400
RUN_ID = re.compile(r"^run-[A-Za-z0-9-]{1,80}$")
SUMMARY = ("run_id", "question", "status", "stage", "message", "reason", "created_at", "updated_at",
           "cached_from", "attempt")


@cache
def _ops_clients():
    import boto3
    return {"cloudwatch": boto3.client("cloudwatch"), "logs": boto3.client("logs"),
            "lambda": boto3.client("lambda"), "sqs": boto3.client("sqs")}


def day(ts: float | None = None) -> str:
    """The UTC day a run belongs to (the by_day index's key)."""
    return datetime.fromtimestamp(ts if ts is not None else time.time(), timezone.utc).strftime("%Y-%m-%d")


def user(event: dict) -> dict:
    claims = ((event.get("requestContext") or {}).get("authorizer") or {}).get("claims") or {}
    groups = claims.get("cognito:groups") or ""
    groups = groups if isinstance(groups, list) else re.findall(r"[\w-]+", groups)
    return {"sub": claims.get("sub"), "email": claims.get("email"), "admin": "admins" in groups}


def respond(status: int, body: dict) -> dict:
    from services.api.handler import respond as base
    return base(status, body)


def route(event: dict) -> dict:
    me = user(event)
    if not me["sub"]:
        return respond(401, {"error": "sign in first"})
    method = event.get("httpMethod")
    parts = [p for p in ((event.get("pathParameters") or {}).get("proxy") or "").split("/") if p]
    match (method, parts):
        case ("GET", ["runs"]):
            return my_runs(me)
        case ("POST", ["runs"]):
            return ask(me, event.get("body"))
        case ("GET", ["runs", run_id]):
            return run(me, run_id)
        case ("GET", ["runs", run_id, "report"]):
            return report(me, run_id)
        case ("GET", ["catalog"]):
            return respond(200, catalog())
        case ("GET", ["ops"]):
            return ops() if me["admin"] else respond(403, {"error": "admins only"})
    return respond(404, {"error": "not found"})


# --- A user's runs ----------------------------------------------------------------
def _summary(item: dict) -> dict:
    out = {k: item[k] for k in SUMMARY if item.get(k) is not None}
    if common.read_answer(item) is not None:
        out["sentence"] = common.read_answer(item)
    out["seconds"] = (item.get("used") or {}).get("seconds")
    out["finished"] = item.get("status") in TERMINAL
    return out


def my_runs(me: dict) -> dict:
    r = table().query(IndexName="by_owner", KeyConditionExpression="#o = :o",
                      ExpressionAttributeNames={"#o": "owner"}, ExpressionAttributeValues={":o": me["sub"]},
                      ScanIndexForward=False, Limit=RECENT)
    return respond(200, {"runs": [_summary(from_dynamo(i)) for i in r.get("Items", [])]})


# Only questions that reached the model count toward a limit: answers from the
# cache and questions the rules turn away cost the model provider nothing.
USED_MODEL = "attribute_not_exists(cached_from) AND #s <> :ca"


def _midnight() -> int:
    return int(datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _count(**query) -> int:
    n, start = 0, None
    while True:
        r = table().query(Select="COUNT", **query, **({"ExclusiveStartKey": start} if start else {}))
        n += int(r.get("Count", 0))
        start = r.get("LastEvaluatedKey")
        if not start:
            return n


def asked_today(sub: str) -> int:
    """This user's questions today (UTC) that used the model."""
    return _count(IndexName="by_owner", KeyConditionExpression="#o = :o AND created_at >= :t",
                  FilterExpression=USED_MODEL, ExpressionAttributeNames={"#o": "owner", "#s": "status"},
                  ExpressionAttributeValues={":o": sub, ":t": _midnight(), ":ca": "cant_answer"})


def site_asked_today() -> int:
    """Every web user's questions today (UTC) that used the model. API-key runs (canary, gate) don't count."""
    return _count(IndexName="by_day", KeyConditionExpression="#d = :d AND created_at >= :t",
                  FilterExpression=f"attribute_exists(#o) AND {USED_MODEL}",
                  ExpressionAttributeNames={"#d": "day", "#o": "owner", "#s": "status"},
                  ExpressionAttributeValues={":d": day(), ":t": _midnight(), ":ca": "cant_answer"})


def ask(me: dict, body: str | None) -> dict:
    """Anyone can sign up (Phase 9), so two limits protect the model provider's free daily quota:
    one per user, and one for the whole site, which leaves room for the deploy's canary and gate.
    Admins have neither."""
    from services.api.handler import submit
    if not me["admin"]:
        limit = int(os.environ.get("WEB_DAILY_LIMIT", "3"))
        used = asked_today(me["sub"])
        if used >= limit:
            return respond(429, {"error": f"you've asked {used} new questions today, the daily limit; it resets at "
                                          "midnight UTC", "limit": limit})
        site_limit = int(os.environ.get("WEB_SITE_DAILY_LIMIT", "15"))
        if site_asked_today() >= site_limit:
            return respond(429, {"error": "the site has answered all the new questions it can today (it runs on a "
                                          "free model tier); it resets at midnight UTC", "limit": site_limit})
    return submit(body, owner={"owner": me["sub"], "owner_email": me["email"] or ""})


def _mine(me: dict, run_id: str) -> dict | None:
    """The run, if it exists and this user may see it."""
    if not RUN_ID.match(run_id or ""):
        return None
    item = table().get_item(Key=run_key(run_id), ConsistentRead=True).get("Item")
    if not item or not (me["admin"] or item.get("owner") == me["sub"]):
        return None
    return from_dynamo(item)


def run(me: dict, run_id: str) -> dict:
    item = _mine(me, run_id)
    if item is None:
        return respond(404, {"error": "no such run"})
    out = _summary(item)
    for k in ("used", "models", "release", "breakdown", "resumed_from", "trace_id", "report_files"):
        if item.get(k) is not None:
            out[k] = item[k]
    out["has_report"] = bool(item.get("report_key")) and item.get("status") == "done"
    if me["admin"]:
        out["owner_email"] = item.get("owner_email")
        if item.get("trace_id"):
            out["trace_url"] = spans_url(item["trace_id"])
    return respond(200, out)


def report(me: dict, run_id: str) -> dict:
    item = _mine(me, run_id)
    if item is None or not item.get("report_key"):
        return respond(404, {"error": "no report for this run"})
    s3, bucket, key = clients()["s3"], env("REPORTS_BUCKET"), item["report_key"]
    markdown = s3.get_object(Bucket=bucket, Key=key)["Body"].read().decode()
    folder = key.rsplit("/", 1)[0]
    files = {name: s3.generate_presigned_url("get_object", Params={"Bucket": bucket, "Key": f"{folder}/{name}"},
                                             ExpiresIn=3600)
             for name in item.get("report_files") or [] if name != key.rsplit("/", 1)[1]}
    return respond(200, {"run_id": run_id, "markdown": markdown, "files": files})


# --- What can be asked --------------------------------------------------------------
@cache
def catalog() -> dict:
    import yaml

    from data import dictionary
    d = dictionary.load()
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(root, "evals", "questions.yaml")) as f:
        questions = yaml.safe_load(f)["questions"]
    examples: dict[str, list[str]] = {}
    for q in questions:
        tag = q["tags"][0]
        examples.setdefault(tag, []).append(q["question"])
    ds = d["dataset"]
    return {
        "dataset": {k: ds.get(k) for k in ("name", "source", "description", "coverage", "currency")},
        "tables": [{"name": n, "grain": t.get("grain"), "use_for": t.get("use_for")} for n, t in d["tables"].items()],
        "definitions": [{"name": n, "formula": v.get("formula"), "note": v.get("note")}
                        for n, v in d["definitions"].items()],
        "out_of_scope": [{"topic": n, "reason": v.get("reason")} for n, v in d["unanswerable"].items()],
        "examples": examples,
    }


# --- The Ops page -------------------------------------------------------------------
def spans_url(trace_id: str) -> str:
    """CloudWatch Logs, the spans log group, filtered to one trace."""
    group = os.environ.get("SPANS_LOG_GROUP", "").replace("/", "$252F")
    region = os.environ.get("AWS_REGION", "us-east-1")
    return (f"https://{region}.console.aws.amazon.com/cloudwatch/home?region={region}#logsV2:log-groups/"
            f"log-group/{group}/log-events$3FfilterPattern$3D{trace_id}")


def pct(xs: list[float], p: float) -> float | None:
    import math
    xs = sorted(xs)
    return xs[max(0, math.ceil(p / 100 * len(xs)) - 1)] if xs else None


def _queue(url: str) -> dict:
    a = _ops_clients()["sqs"].get_queue_attributes(
        QueueUrl=url, AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"])
    a = a.get("Attributes", {})
    return {"waiting": int(a.get("ApproximateNumberOfMessages", 0)),
            "in_flight": int(a.get("ApproximateNumberOfMessagesNotVisible", 0))}


def _safe(fn):
    """One view failing (a missing permission, a throttle) shouldn't blank the page."""
    try:
        return fn()
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"[:200]}


def ops() -> dict:
    prefix = f"analyst-agents-{env('ENV')}"
    region = os.environ.get("AWS_REGION", "us-east-1")
    c = _ops_clients()

    def alarms():
        out = []
        for a in c["cloudwatch"].describe_alarms(AlarmNamePrefix=f"{prefix}-").get("MetricAlarms", []):
            out.append({"name": a["AlarmName"].removeprefix(f"{prefix}-"), "state": a["StateValue"],
                        "reason": a.get("StateReason", "")[:200],
                        "since": a["StateUpdatedTimestamp"].isoformat() if a.get("StateUpdatedTimestamp") else None})
        return sorted(out, key=lambda a: (a["state"] != "ALARM", a["name"]))

    def live():
        fn = f"{prefix}-orchestrator"
        alias = c["lambda"].get_alias(FunctionName=fn, Name="live")
        weights = (alias.get("RoutingConfig") or {}).get("AdditionalVersionWeights") or {}
        image = c["lambda"].get_function(FunctionName=fn, Qualifier=alias["FunctionVersion"])["Code"]["ImageUri"]
        return {"version": alias["FunctionVersion"], "release": image.rsplit(":", 1)[-1],
                "canary": [{"version": v, "share": round(w * 100)} for v, w in weights.items()]}

    def latest_eval():
        # Results come oldest first, in pages (some empty): read to the end, keep the last
        events, kwargs = [], {}
        for _ in range(20):
            r = c["logs"].filter_log_events(logGroupName=f"/aws/lambda/{prefix}-evaluator",
                                            filterPattern='"eval_finished"',
                                            startTime=int((time.time() - EVAL_LOOKBACK_S) * 1000), **kwargs)
            events += r.get("events", [])
            if not r.get("nextToken"):
                break
            kwargs = {"nextToken": r["nextToken"]}
        if not events:
            return None
        events.sort(key=lambda e: e["timestamp"])
        msg = events[-1]["message"]
        e = json.loads(msg[msg.index("{"):])
        return {"accuracy": e["accuracy"], "correct": e["correct"], "total": e["total"], "release": e.get("release"),
                "at": datetime.fromtimestamp(events[-1]["timestamp"] / 1000, timezone.utc).isoformat(),
                "misses": [{"id": r["id"], "detail": str(r.get("detail", ""))[:160]}
                           for r in e.get("rows", []) if not r.get("correct")]}

    def runs():
        items: list[dict] = []
        for d in (day(), day(time.time() - 86400)):
            r = table().query(IndexName="by_day", KeyConditionExpression="#d = :d",
                              ExpressionAttributeNames={"#d": "day"}, ExpressionAttributeValues={":d": d},
                              ScanIndexForward=False, Limit=OPS_RUNS)
            items += [from_dynamo(i) for i in r.get("Items", [])]
        cutoff = time.time() - 86400
        items = [i for i in items if i.get("created_at", 0) >= cutoff][:OPS_RUNS]
        rows = []
        for i in items:
            row = _summary(i) | {"owner_email": i.get("owner_email"), "tokens": (i.get("used") or {}).get("tokens"),
                                 "model_calls": (i.get("used") or {}).get("model_calls"),
                                 "share": (i.get("breakdown") or {}).get("share")}
            if i.get("trace_id"):
                row["trace_url"] = spans_url(i["trace_id"])
            rows.append(row)
        finished = [r for r in rows if r["finished"] and r.get("seconds") is not None]
        secs = [r["seconds"] for r in finished]
        shares: dict[str, list[float]] = {}
        for r in rows:
            for k, v in (r.get("share") or {}).items():
                shares.setdefault(k, []).append(v)
        return {"rows": rows, "stats": {
            "total": len(rows),
            "by_status": {s: sum(r["status"] == s for r in rows) for s in sorted({r["status"] for r in rows})},
            "p50_s": pct(secs, 50), "p95_s": pct(secs, 95),
            "tokens": sum(r.get("tokens") or 0 for r in rows),
            "cache_hits": sum(1 for r in rows if r.get("cached_from")),
            "mean_share": {k: round(sum(v) / len(v), 1) for k, v in sorted(shares.items())},
        }}

    queue_url = env("QUEUE_URL")
    return respond(200, {
        "env": env("ENV"), "region": region, "checked_at": datetime.now(timezone.utc).isoformat(),
        "alarms": _safe(alarms),
        "queue": _safe(lambda: _queue(queue_url)),
        "dead_letter": _safe(lambda: _queue(f"{queue_url}-dlq")),
        "live": _safe(live),
        "latest_eval": _safe(latest_eval),
        "runs": _safe(runs),
        "links": {"dashboard": f"https://{region}.console.aws.amazon.com/cloudwatch/home?region={region}"
                               f"#dashboards/dashboard/{os.environ.get('DASHBOARD', prefix)}"},
    })
