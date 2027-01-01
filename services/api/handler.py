"""The API function (steps 4.2, 4.4, 4.5), behind API Gateway:

    POST /runs        {"question": "..."}  -> 202 {run_id, status: "queued"}
                      or 200 {run_id, status: "cant_answer", reason} for a clearly
                      unanswerable question (the cheap input rules, no queue, no model)
    GET  /runs/{id}   -> the run's status and stage; when done, a report link that
                      expires after an hour (presigned URL)
    /web/...          the web app's routes, signed in with Cognito (Phase 9): services/api/web.py

The order on submit matters (design 0.5, "lost message"): the record is written,
then the message is sent, and only then is the run ID returned. If sending fails,
the record is marked failed and the caller gets an error, never a run ID that
nothing will ever process.
"""

import json
import os

from services import common
from services.common import (SCHEMA_VERSION, TERMINAL, cache_key, clients, env, from_dynamo, now, release,
                             run_key, table, update_run)

MAX_QUESTION_CHARS = 500
LINK_SECONDS = 3600


def respond(status: int, body: dict) -> dict:
    headers = {"Content-Type": "application/json"}
    if os.environ.get("ALLOWED_ORIGIN"):      # the web app (Phase 9): the browser may read the answer
        headers |= {"Access-Control-Allow-Origin": os.environ["ALLOWED_ORIGIN"], "Vary": "Origin"}
    return {"statusCode": status, "headers": headers, "body": json.dumps(body, indent=2)}


def submit(body: str | None, owner: dict | None = None) -> dict:
    """owner: {"owner": <Cognito user ID>, "owner_email": ...} for the web app's runs (Phase 9)."""
    from services.api.web import day
    from agents.pipeline import new_run_id
    from rules import switch
    from rules.classifier import classify

    try:
        question = (json.loads(body or "{}").get("question") or "").strip()
    except (ValueError, AttributeError):
        return respond(400, {"error": 'send JSON like {"question": "..."}'})
    if not question:
        return respond(400, {"error": 'send JSON like {"question": "..."}'})
    if len(question) > MAX_QUESTION_CHARS:
        return respond(400, {"error": f"the question is longer than {MAX_QUESTION_CHARS} characters"})

    run_id = new_run_id()
    record = {**run_key(run_id), "run_id": run_id, "question": question, "created_at": now(),
              "updated_at": now(), "schema_version": SCHEMA_VERSION, "day": day(), **(owner or {})}

    early = classify(question).early_exit if switch.enabled() else None
    if early is not None:   # clearly unanswerable: answered here, never queued
        table().put_item(Item={**record, "status": "cant_answer", "stage": "cant_answer",
                               "reason": early.message})
        print(json.dumps({"run_id": run_id, "event": "early_exit", "reason": early.reason}))  # 6.4
        return respond(200, {"run_id": run_id, "status": "cant_answer", "reason": early.message})

    # The cache (4.9): the same question, on the same data, from the same release.
    # An eventually consistent read is fine here: a miss only costs a recompute (4.8)
    hit = table().get_item(Key=cache_key(question)).get("Item")
    if hit and int(hit.get("expires_at", 0)) > now():
        table().put_item(Item={**record, "status": "done", "stage": "done", "message": "answered from the cache",
                               "cached_from": hit["run_id"], "release": release(),
                               **common.answer_fields(common.read_answer(hit)),
                               **{k: hit[k] for k in ("report_key", "report_files") if k in hit}})
        print(json.dumps({"run_id": run_id, "event": "cache_hit", "cached_from": hit["run_id"]}))
        return respond(200, {"run_id": run_id, "status": "done", "cached": True, "sentence": common.read_answer(hit),
                             "check": f"GET /runs/{run_id}"})

    table().put_item(Item={**record, "status": "queued", "stage": "queued", "message": "waiting in the queue",
                           "release": release()},
                     ConditionExpression="attribute_not_exists(pk)")
    try:
        clients()["sqs"].send_message(QueueUrl=env("QUEUE_URL"), MessageBody=json.dumps(
            {"schema_version": SCHEMA_VERSION, "run_id": run_id, "question": question}))
    except Exception as e:
        update_run(run_id, status="failed", stage="failed", reason=f"could not queue the run: {type(e).__name__}")
        return respond(503, {"error": "could not queue the run, try again", "run_id": run_id})
    return respond(202, {"run_id": run_id, "status": "queued",
                         "check": f"GET /runs/{run_id}"})


def status(run_id: str) -> dict:
    item = table().get_item(Key=run_key(run_id), ConsistentRead=True).get("Item")  # 4.8: strongly consistent
    if not item:
        return respond(404, {"error": f"no run {run_id}"})
    run = from_dynamo(item)
    body = {k: run.get(k) for k in ("run_id", "status", "stage", "message", "question", "reason",
                                    "used", "attempt", "resumed_from", "cached_from", "release", "models",
                                    "created_at", "updated_at") if run.get(k) is not None}
    if common.read_answer(run) is not None:
        body["sentence"] = common.read_answer(run)     # the API's own field name doesn't change (7.7)
    if run.get("status") == "done" and run.get("report_key"):
        body["report_url"] = clients()["s3"].generate_presigned_url(
            "get_object", Params={"Bucket": env("REPORTS_BUCKET"), "Key": run["report_key"]},
            ExpiresIn=LINK_SECONDS)
        body["report_url_expires_in_s"] = LINK_SECONDS
    body["finished"] = run.get("status") in TERMINAL
    return respond(200, body)


def handler(event, context=None) -> dict:
    method = event.get("httpMethod")
    if method == "POST" and event.get("resource") == "/runs":
        return submit(event.get("body"))
    if method == "GET" and event.get("resource") == "/runs/{id}":
        return status((event.get("pathParameters") or {}).get("id", ""))
    if event.get("resource") == "/web/{proxy+}":
        from services.api import web
        return web.route(event)
    return respond(404, {"error": "not found"})
