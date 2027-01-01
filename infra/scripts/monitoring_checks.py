"""Phase 6 checks against a deployed environment (dev).

    uv run python infra/scripts/monitoring_checks.py dev [breakdown,spans,eval,alarm,metrics]

breakdown  one real question; its record must carry the time breakdown (6.3)
spans      that run's spans must be in the spans log group, by trace ID (6.1)
eval       start the nightly evaluator now and wait for its accuracy line (6.6)
alarm      put one alarm in ALARM by hand: the alarm's history must show the email
           notification was sent (6.5; whether it arrived, only the inbox can say)
metrics    which custom metrics have data so far (6.4)
"""

import json
import sys
import time
import uuid
from decimal import Decimal

import boto3

ENV = sys.argv[1] if len(sys.argv) > 1 else "dev"
if ENV == "prod":
    sys.exit("run the checks in dev")
WHICH = sys.argv[2].split(",") if len(sys.argv) > 2 else ["breakdown", "spans", "eval", "alarm", "metrics"]
PREFIX = f"analyst-agents-{ENV}"
logs, cw, lam = boto3.client("logs"), boto3.client("cloudwatch"), boto3.client("lambda")
results, state = {}, {}


def plain(x):
    return json.loads(json.dumps(x, default=lambda d: float(d) if isinstance(d, Decimal) else str(d)))


def check_breakdown():
    ddb, sqs = boto3.resource("dynamodb").Table(f"{PREFIX}-runs"), boto3.client("sqs")
    q, run_id = "How many orders were placed in 2010?", f"run-p6-{uuid.uuid4().hex[:8]}"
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
    r = plain(r)
    state.update(run_id=run_id, trace_id=r.get("trace_id"), since=int(t * 1000) - 5000)
    b = r.get("breakdown") or {}
    results["breakdown"] = {"run_id": run_id, "status": r["status"], "sentence": (r.get("answer") or r.get("sentence")),
                            "trace_id": r.get("trace_id"), "breakdown": b,
                            "pass": r["status"] == "done" and bool(b.get("ms"))
                            and round(sum(b.get("share", {}).values())) == 100}
    print("6.3", json.dumps(results["breakdown"]))


def check_spans():
    tid, found = state.get("trace_id"), []
    for _ in range(12):                          # the exporter and X-Ray take a little while
        found = logs.filter_log_events(logGroupName=f"/analyst-agents/{ENV}/spans", filterPattern=f'"{tid}"',
                                       startTime=state["since"]).get("events", []) if tid else []
        if found:
            break
        time.sleep(10)
    names = []
    for e in found:
        try:
            names.append(json.loads(e["message"]).get("name"))
        except ValueError:
            pass
    results["spans"] = {"trace_id": tid, "spans": len(found), "names": sorted(set(n for n in names if n))[:20],
                        "pass": len(found) > 3}
    print("6.1", json.dumps(results["spans"]))


def check_eval():
    since = int(time.time() * 1000)
    lam.invoke(FunctionName=f"{PREFIX}-evaluator", InvocationType="Event", Payload=b"{}")
    line = None
    for _ in range(90):                          # up to 15 minutes
        time.sleep(10)
        ev = logs.filter_log_events(logGroupName=f"/aws/lambda/{PREFIX}-evaluator",
                                    filterPattern='"eval_finished"', startTime=since).get("events", [])
        if ev:
            line = json.loads(ev[0]["message"][ev[0]["message"].index("{"):])
            break
    results["eval"] = {"accuracy": line and line["accuracy"], "correct": line and line["correct"],
                       "total": line and line["total"],
                       "rows": line and [(r["id"], r["correct"], r["seconds"], r["detail"][:60]) for r in line["rows"]],
                       "pass": bool(line)}
    print("6.6", json.dumps(results["eval"]))


def check_alarm():
    name = f"{PREFIX}-dlq-not-empty"
    since = time.time()
    cw.set_alarm_state(AlarmName=name, StateValue="ALARM",
                       StateReason="Test alarm (Phase 6 check): nothing is wrong, this checks the email path")
    sent = None
    for _ in range(12):
        time.sleep(5)
        for h in cw.describe_alarm_history(AlarmName=name, HistoryItemType="Action",
                                           MaxRecords=10)["AlarmHistoryItems"]:
            if h["Timestamp"].timestamp() >= since - 1:
                sent = h["HistorySummary"]
                break
        if sent:
            break
    sns = boto3.client("sns")
    topic = [t["TopicArn"] for t in sns.list_topics()["Topics"] if t["TopicArn"].endswith(f"{PREFIX}-alarms")]
    sub = [s["SubscriptionArn"] for s in sns.list_subscriptions_by_topic(TopicArn=topic[0])["Subscriptions"]] \
        if topic else []
    results["alarm"] = {"alarm": name, "action": sent,
                        "subscription": "confirmed" if sub and sub[0].startswith("arn:") else (sub or ["none"])[0],
                        "pass": bool(sent) and "Successfully" in sent}
    print("6.5", json.dumps(results["alarm"]))


def check_metrics():
    have = sorted({m["MetricName"] for m in cw.list_metrics(Namespace=f"AnalystAgents/{ENV}")["Metrics"]})
    results["metrics"] = {"with_data": have, "pass": "RunsDone" in have}
    print("6.4", json.dumps(results["metrics"]))


if __name__ == "__main__":
    steps = {"breakdown": check_breakdown, "spans": check_spans, "eval": check_eval, "alarm": check_alarm,
             "metrics": check_metrics}
    for w in WHICH:
        steps[w]()
    path = f"runs/monitoring-checks-{time.strftime('%Y%m%d-%H%M%S')}.json"
    with open(path, "w") as f:
        json.dump(results, f, indent=2, default=str)
    print("\n".join(f"{k:10s} {'PASS' if v['pass'] else 'FAIL'}" for k, v in results.items()))
    print("saved", path)
