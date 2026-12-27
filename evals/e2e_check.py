"""The eval runner (steps 2.5, 2.10): all 30 questions through answer(),
scored on accuracy, time and cost, with the rules layer on, off, or both.

    uv run python -m evals.e2e_check                 # all 30, rules on (needs Ollama and a Groq key)
    uv run python -m evals.e2e_check --only q20,q27  # some of them
    uv run python -m evals.e2e_check --rules both    # rules on, then off, and the comparison
    uv run python -m evals.e2e_check --trace         # every run's trace to Jaeger (2.9)
    uv run python -m evals.e2e_check --smoke         # 5 questions, one per path (2.11)

Every run also writes baseline-rules-<on|off>.json: each agent's input and
output per question, for the per-agent replay tests (evals/agent_check.py).

Cost has two columns: what the run really cost (the provider's price: $0 on
Ollama and Groq's free tier), and what the same tokens would cost on the paid
eval profile (config/models.yaml, profile `eval`), so runs on free models
still say what they would cost.

Each question goes classify -> retrieve -> plan -> Analyst -> sandbox, with
nothing hand-written in between, and is scored against the gold answer
(evals/gold_answers.json):
  number    the plan's answer key, within the question's tolerance
            (0.5%, or exact for counts)
  ranking   the plan's first group column, the top N keys in order
  table     every gold row: same key, value within 0.5%
  refusal   ended as "can't answer". An early exit must give the right
            reason; a refusal by the Planner names the missing data in words
A refusal of an answerable question is a failure (the worst kind: FR-4 says
answer what the data can answer).

"Correct" means the numbers are right (the Writer's sentence is checked by
its own number check, 2.7). Since 2.6 every answer is reviewed; the summary
shows how many were sent back, fixed by a send-back, or approved while still
wrong (the Reviewer's misses).

With rules off (RULES=off, rules/switch.py) there is no early exit, no rule
plan (the model Planner plans everything), every data rule goes into every
prompt, and only essential checks run. Same questions, same models, same
judge: the difference is what the rules are worth (NFR-17).
"""

import argparse
import json
import math
import os
import time
from datetime import datetime

from agents.model_layer import ModelError, call_log, resolve
from agents.model_layer.config import load_config
from agents.pipeline import Answer, answer
from evals import baseline
from observability import tracing
from evals.analyst_check import GOLD, ROOT, RUNS, score
from evals.gold import load_questions
from evals.planner_check import check_for


def judge(q: dict, a: Answer, gold: dict) -> tuple[bool, str]:
    if q["kind"] == "refusal":
        if a.status != "cant_answer":
            return False, f"ANSWERED an unanswerable question ({a.status})"
        if a.refusal_key and a.refusal_key != q["reason"]:
            return False, f"refused for the wrong reason: {a.refusal_key} vs {q['reason']}"
        return True, f"refused: {a.reason[:70]}"
    if a.status == "cant_answer":
        return False, f"REFUSED an answerable question: {a.reason[:70]}"
    if a.status == "failed":
        return False, f"failed: {(a.reason or '')[:90]}"
    return score(a.result, check_for(a.plan, q), gold)


# The smoke test (2.11): one question per path through the pipeline, ~2 min.
# A filtered number, a monthly table with a chart, a top-10 ranking, a question
# only the model Planner can plan, and a refusal.
SMOKE = ["q03", "q05", "q17", "q20", "q27"]


def _pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[max(0, math.ceil(p * len(xs)) - 1)] if xs else 0.0


def eval_price() -> tuple[float, float]:
    """USD per 1M input/output tokens of the paid eval profile's model (from
    the config's price table: no API key needed to read a price)."""
    cfg = load_config()
    m = cfg["profiles"]["eval"]["default"]
    info = cfg["models"][f"{m['provider']}/{m['model']}"]
    return float(info["input"]), float(info["output"])


def run_one(q: dict, gold: dict, profile: str | None, run_id: str, price: tuple[float, float]) -> dict:
    started = time.monotonic()
    try:
        a = answer(q["question"], profile=profile, run_id=run_id, save=None)
    except ModelError as e:
        return {"question_id": q["id"], "kind": q["kind"], "correct": False, "status": "error",
                "detail": f"model error: {e}", "seconds": round(time.monotonic() - started, 1)}
    secs = time.monotonic() - started
    ok, detail = judge(q, a, gold)
    calls = call_log.for_run(run_id)
    tin, tout = sum(c.input_tokens for c in calls), sum(c.output_tokens for c in calls)
    return {
        "question_id": q["id"], "kind": q["kind"], "correct": ok, "detail": detail,
        "status": a.status, "reason": a.reason, "plan_source": a.plan.source if a.plan else "-",
        "model_calls": len(calls), "input_tokens": tin, "output_tokens": tout,
        "groq_tokens": sum(c.input_tokens + c.output_tokens for c in calls if c.provider == "groq"),
        "cost_usd": round(sum(c.cost_usd for c in calls), 6),
        "cost_at_eval_price": round((tin * price[0] + tout * price[1]) / 1e6, 6),
        "fixes": a.analysis.fixes if a.analysis else 0, "seconds": round(secs, 1),
        "send_backs": a.send_backs, "stopped_by": a.stopped_by, "used": a.used,
        "trace_id": a.trace_id, "notes": a.notes,
        "reviews": [{"verdict": v.verdict, "cause": v.cause, "reason": v.reason, "by": v.source}
                    for v in a.reviews],
        "sentence": a.report.sentence if a.report else None,
        "sentence_by": a.writing.sentence_by if a.writing else None,
        "stages": [s.__dict__ for s in a.stages],
        "plan": {k: v for k, v in (a.plan.__dict__ if a.plan else {}).items() if k != "changes"},
        "code": a.analysis.code if a.analysis else None,
        "agents": baseline.agent_io(a),     # every agent's input and output, for replay (2.11)
    }


def run_all(questions: list[dict], gold: dict, profile: str | None, rules: str, stamp: str,
            out_dir) -> list[dict]:
    os.environ["RULES"] = rules
    price = eval_price()
    print(f"\n=== rules {rules} ===")
    print(f"{'q':4} {'ok':3} {'ending':11} {'plan':5} {'calls':5} {'tokens':>7} {'fixes':5} {'sb':2} "
          f"{'secs':>5}  detail")
    rows = []
    for q in questions:
        row = run_one(q, gold[q["id"]], profile, f"{stamp}-{rules}-{q['id']}", price)
        rows.append(row)
        if row["status"] == "error":
            print(f"{q['id']:4} ERR  {row['detail']}")
        else:
            print(f"{q['id']:4} {'yes' if row['correct'] else 'NO':3} {row['status']:11} "
                  f"{row['plan_source']:5} {row['model_calls']:5} "
                  f"{row['input_tokens'] + row['output_tokens']:7} {row['fixes']:5} {row['send_backs']:2} "
                  f"{row['seconds']:5.1f}  {row['detail'][:90]}")
        (out_dir / f"rules-{rules}.json").write_text(json.dumps(   # after every question
            {"rules": rules, "profile": profile, "results": rows}, indent=2, default=str))
    (out_dir / f"baseline-rules-{rules}.json").write_text(json.dumps(
        baseline.make(rows, out_dir.name, rules), indent=1, default=str) + "\n")
    return rows


def summarize(rows: list[dict]) -> dict:
    done = [r for r in rows if r.get("status") != "error"]
    answerable = [r for r in rows if r["kind"] != "refusal"]
    refusals = [r for r in rows if r["kind"] == "refusal"]
    secs = [r["seconds"] for r in done]
    reviewed = [r for r in done if r.get("reviews")]
    return {
        "questions": len(rows), "correct": sum(r["correct"] for r in rows),
        "answerable_correct": sum(r["correct"] for r in answerable), "answerable": len(answerable),
        "refusals_correct": sum(r["correct"] for r in refusals), "refusals": len(refusals),
        "false_refusals": sum(r.get("status") == "cant_answer" for r in answerable),
        "failed": sum(r.get("status") == "failed" for r in rows),
        "errors": sum(r.get("status") == "error" for r in rows),
        "stopped_by_limit": sum(bool(r.get("stopped_by")) for r in done),
        "plans_by_rules": sum(r["plan_source"] == "rules" for r in done),
        "plans_by_model": sum(r["plan_source"] == "model" for r in done),
        "model_calls": sum(r["model_calls"] for r in done),
        "input_tokens": sum(r["input_tokens"] for r in done),
        "output_tokens": sum(r["output_tokens"] for r in done),
        "groq_tokens": sum(r["groq_tokens"] for r in done),
        "cost_usd": round(sum(r["cost_usd"] for r in done), 4),
        "cost_at_eval_price": round(sum(r["cost_at_eval_price"] for r in done), 4),
        "seconds_total": round(sum(secs)), "seconds_p50": _pct(secs, 0.5), "seconds_p95": _pct(secs, 0.95),
        "max_tokens_one_run": max((r["input_tokens"] + r["output_tokens"] for r in done), default=0),
        "max_calls_one_run": max((r["model_calls"] for r in done), default=0),
        "send_backs": sum(r["send_backs"] for r in done),
        "fixed_by_send_back": sum(r["correct"] and r["send_backs"] > 0 for r in done),
        "approved_but_wrong": [r["question_id"] for r in reviewed
                               if r["reviews"][-1]["verdict"] == "approve" and not r["correct"]],
    }


def print_summary(rules: str, s: dict) -> None:
    print(f"\nrules {rules}: correct {s['correct']}/{s['questions']}  |  answerable "
          f"{s['answerable_correct']}/{s['answerable']}  |  refusals {s['refusals_correct']}/{s['refusals']}"
          f"  |  false refusals {s['false_refusals']}  |  failed {s['failed']}  |  errors {s['errors']}"
          f"  |  stopped by a limit {s['stopped_by_limit']}")
    print(f"  plans: rules {s['plans_by_rules']}, model {s['plans_by_model']}  |  model calls {s['model_calls']}"
          f" (max {s['max_calls_one_run']} in one run)  |  tokens in {s['input_tokens']:,} / out "
          f"{s['output_tokens']:,} (max {s['max_tokens_one_run']:,} in one run; Groq {s['groq_tokens']:,})")
    print(f"  cost: ${s['cost_usd']:.4f} actual, ${s['cost_at_eval_price']:.4f} at the eval profile's price"
          f"  |  time {s['seconds_total']} s, p50 {s['seconds_p50']} s, p95 {s['seconds_p95']} s")
    print(f"  Reviewer: send-backs {s['send_backs']}  |  fixed by a send-back {s['fixed_by_send_back']}  |  "
          f"approved but wrong {s['approved_but_wrong'] or 0}")


COMPARE = [("Correct", "correct", "{}/{questions}"),
           ("Answerable correct", "answerable_correct", "{}/{answerable}"),
           ("Refusals correct", "refusals_correct", "{}/{refusals}"), ("False refusals", "false_refusals", "{}"),
           ("Failed", "failed", "{}"), ("Approved but wrong", "approved_but_wrong", "{}"),
           ("Model calls", "model_calls", "{:,}"), ("Input tokens", "input_tokens", "{:,}"),
           ("Output tokens", "output_tokens", "{:,}"), ("Cost at eval price", "cost_at_eval_price", "${:.4f}"),
           ("Time, total", "seconds_total", "{} s"), ("Time, p50 per question", "seconds_p50", "{} s"),
           ("Time, p95 per question", "seconds_p95", "{} s"), ("Send-backs", "send_backs", "{}")]


def comparison(on: dict, off: dict) -> str:
    lines = ["| | Rules on | Rules off |", "|---|---|---|"]
    for label, key, fmt in COMPARE:
        a, b = on[key], off[key]
        if isinstance(a, list):
            a, b = len(a), len(b)
        lines.append(f"| {label} | {fmt.format(a, **on)} | {fmt.format(b, **off)} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", help="comma-separated question ids")
    ap.add_argument("--smoke", action="store_true", help=f"the 5-question smoke test: {', '.join(SMOKE)}")
    ap.add_argument("--profile", help="model profile for every agent (default: config)")
    ap.add_argument("--rules", choices=["on", "off", "both"], default="on")
    ap.add_argument("--trace", action="store_true", help="send every run's trace to Jaeger")
    args = ap.parse_args()
    tracing_on = tracing.setup(tracing.DEFAULT_ENDPOINT if args.trace else None)

    questions = load_questions()
    only = args.only.split(",") if args.only else SMOKE if args.smoke else None
    if only:
        questions = [q for q in questions if q["id"] in only]
    gold = json.loads(GOLD.read_text())
    p, an, rv = (resolve(x, args.profile) for x in ("planner", "analyst", "reviewer"))
    stamp = datetime.now().strftime("eval-%Y%m%d-%H%M%S")
    out_dir = RUNS / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Eval: {len(questions)} questions | Planner {p.provider}/{p.model} | Analyst "
          f"{an.provider}/{an.model} | Reviewer {rv.provider}/{rv.model} | eval price "
          f"${eval_price()[0]}/${eval_price()[1]} per 1M tokens in/out")

    summaries = {}
    for rules in (["on", "off"] if args.rules == "both" else [args.rules]):
        rows = run_all(questions, gold, args.profile, rules, stamp, out_dir)
        summaries[rules] = summarize(rows)
        print_summary(rules, summaries[rules])
    (out_dir / "summary.json").write_text(json.dumps(summaries, indent=2))
    if len(summaries) == 2:
        table = comparison(summaries["on"], summaries["off"])
        (out_dir / "comparison.md").write_text(table + "\n")
        print("\n" + table)
    if tracing_on:
        tracing.flush()
        print(f"traces: {tracing.JAEGER_UI} (service {tracing.SERVICE}, tag run_id={stamp}-...)")
    print(f"details: {out_dir.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
