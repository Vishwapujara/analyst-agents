"""The nightly evaluation (Phase 6, step 6.6): is the deployed system still right?

EventBridge Scheduler calls this every night. It asks the 5 smoke questions
(one per path through the pipeline, evals/e2e_check.py SMOKE) through the same
cloud path real runs take: cloud models, the sandbox function, the cloud
catalog. It judges each answer against the gold answers with the eval runner's
own judge, and logs one line:

    {"event": "eval_finished", "accuracy": 0.8, "correct": 4, "total": 5, "release": ..., "rows": [...]}

A log metric filter turns `accuracy` into the EvalAccuracy metric (kept 15
months: that is the accuracy-over-time history), with an alarm below 0.8.
Reports aren't saved (save=None) and the cache isn't used: every night is a
fresh answer from the release that is live.
"""

import json
import os
import time
from datetime import datetime, timezone

from observability import tracing
from services.common import release


def run(ids: list[str] | None = None) -> dict:
    from agents.pipeline import answer
    from evals.analyst_check import GOLD
    from evals.e2e_check import SMOKE, judge
    from evals.gold import load_questions
    from services.orchestrator.handler import load_data, load_keys, remote_run_code

    load_keys()
    load_data()
    gold = json.loads(GOLD.read_text())
    questions = {q["id"]: q for q in load_questions()}
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    rows = []
    for qid in ids or SMOKE:
        q, run_id, t = questions[qid], f"eval-{stamp}-{qid}", time.monotonic()
        remote = {"run_code": lambda code, rid=run_id: remote_run_code(code, rid)} \
            if os.environ.get("SANDBOX_FUNCTION") else {}
        try:
            a = answer(q["question"], profile=os.environ.get("MODEL_PROFILE", "cloud"), run_id=run_id,
                       save=None, **remote)
            ok, detail = judge(q, a, gold.get(qid, {}))     # this question's gold answer
            status = a.status
        except Exception as e:                 # one broken question must not hide the others
            ok, detail, status = False, f"error: {type(e).__name__}: {str(e)[:150]}", "error"
        rows.append({"id": qid, "correct": ok, "status": status, "detail": detail[:160],
                     "seconds": round(time.monotonic() - t, 1)})
    correct = sum(r["correct"] for r in rows)
    out = {"event": "eval_finished", "accuracy": round(correct / len(rows), 3), "correct": correct,
           "total": len(rows), "release": release(), "rows": rows}
    print(json.dumps(out))
    return out


def handler(event, context=None) -> dict:
    tracing.setup_cloud()
    try:
        return run((event or {}).get("questions"))
    finally:
        tracing.flush()
