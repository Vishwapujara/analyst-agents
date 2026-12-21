"""The first end-to-end eval (step 2.5): all 30 questions through answer().

    uv run python -m evals.e2e_check                 # all 30 (needs Ollama, and a Groq key for the Planner)
    uv run python -m evals.e2e_check --only q20,q27  # some of them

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

Reviewer and Writer are not built yet (2.6, 2.7), so "correct" here means
the numbers are right, not that the report is.
"""

import argparse
import json
import time
from datetime import datetime

from agents.model_layer import ModelError, resolve
from agents.pipeline import Answer, answer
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


def _stage_ms(a: Answer, name: str) -> int:
    return sum(s.ms for s in a.stages if s.name == name)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", help="comma-separated question ids")
    ap.add_argument("--profile", help="model profile for every agent (default: config)")
    args = ap.parse_args()

    questions = load_questions()
    if args.only:
        questions = [q for q in questions if q["id"] in args.only.split(",")]
    gold = json.loads(GOLD.read_text())
    p, an = resolve("planner", args.profile), resolve("analyst", args.profile)
    run_id = datetime.now().strftime("e2e-%Y%m%d-%H%M%S")
    print(f"End to end: {len(questions)} questions | Planner {p.provider}/{p.model} (only when the "
          f"rules are unsure) | Analyst {an.provider}/{an.model}\n")
    print(f"{'q':4} {'ok':3} {'ending':11} {'plan':5} {'calls':5} {'in tok':>7} {'fixes':5} {'secs':>5}  detail")

    rows = []
    for q in questions:
        started = time.monotonic()
        try:
            a = answer(q["question"], profile=args.profile, run_id=f"{run_id}-{q['id']}")
        except ModelError as e:
            print(f"{q['id']:4} ERR  {e}")
            rows.append({"question_id": q["id"], "kind": q["kind"], "correct": False,
                         "detail": f"model error: {e}"})
            continue
        secs = time.monotonic() - started
        ok, detail = judge(q, a, gold[q["id"]])
        plan_by = a.plan.source if a.plan else "-"
        fixes = a.analysis.fixes if a.analysis else 0
        print(f"{q['id']:4} {'yes' if ok else 'NO':3} {a.status:11} {plan_by:5} {a.model_calls:5} "
              f"{a.input_tokens:7} {fixes:5} {secs:5.1f}  {detail[:100]}")
        rows.append({
            "question_id": q["id"], "kind": q["kind"], "correct": ok, "detail": detail,
            "status": a.status, "reason": a.reason, "plan_source": plan_by,
            "model_calls": a.model_calls, "input_tokens": a.input_tokens,
            "output_tokens": a.output_tokens, "fixes": fixes, "seconds": round(secs, 1),
            "stages": [s.__dict__ for s in a.stages],
            "plan": {k: v for k, v in (a.plan.__dict__ if a.plan else {}).items() if k != "changes"},
            "code": a.analysis.code if a.analysis else None,
        })
        RUNS.mkdir(exist_ok=True)   # saved after every question: a crash loses nothing
        (RUNS / f"{run_id}.json").write_text(json.dumps(
            {"planner": f"{p.provider}/{p.model}", "analyst": f"{an.provider}/{an.model}",
             "results": rows}, indent=2, default=str))

    done = [r for r in rows if "status" in r]
    answerable = [r for r in rows if r["kind"] != "refusal"]
    refusals = [r for r in rows if r["kind"] == "refusal"]
    print(f"\ncorrect {sum(r['correct'] for r in rows)}/{len(rows)}  |  answerable "
          f"{sum(r['correct'] for r in answerable)}/{len(answerable)}  |  refusals "
          f"{sum(r['correct'] for r in refusals)}/{len(refusals)}  |  false refusals "
          f"{sum(r.get('status') == 'cant_answer' for r in answerable)}")
    print(f"plans: rules {sum(r['plan_source'] == 'rules' for r in done)}, model "
          f"{sum(r['plan_source'] == 'model' for r in done)}  |  model calls "
          f"{sum(r['model_calls'] for r in done)}  |  tokens in {sum(r['input_tokens'] for r in done):,} "
          f"/ out {sum(r['output_tokens'] for r in done):,}  |  time {sum(r['seconds'] for r in done):.0f} s")
    print(f"details: {(RUNS / f'{run_id}.json').relative_to(ROOT)}")


if __name__ == "__main__":
    main()
