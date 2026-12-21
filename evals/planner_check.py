"""Measure the model Planner (step 2.5): only the questions the rules can't plan.

    uv run python -m evals.planner_check                  # both parts, default profile
    uv run python -m evals.planner_check --part eval      # unsure eval questions, end to end
    uv run python -m evals.planner_check --part tricky    # tricky phrasings, plans only
    uv run python -m evals.planner_check --profile fast   # another model for both agents
    uv run python -m evals.planner_check --planner-profile fast   # Planner on Groq, Analyst local
    uv run python -m evals.planner_check --part eval --only q22   # given questions, rules or model

Part "eval": every answerable eval question the rule-based planner is unsure
about (4 when written: q11 q15 q20 q22) goes through the model Planner, then
the real Analyst and sandbox, and is scored against the gold answer. The
plan names where its answer is, and that is what the score reads. A refusal
of one of these is a failure (they are all answerable; q15 says "cost" but
is about price).

Part "tricky": the tricky phrasings the rules are unsure about get a plan
only (there are no gold answers for them). Good = refuses exactly the ones
needing data we don't have, and otherwise names every table they need.
"""

import argparse
import json
import time
from datetime import datetime

import yaml

from agents.analyst import AnalystTask, run_analyst
from agents.model_layer import ModelError, resolve
from agents.planner import Plan, make_plan, plan
from agents.retriever import retrieve
from evals.analyst_check import GOLD, RUNS, ROOT, TOLERANCE, score
from evals.gold import load_questions
from evals.retriever_check import TRICKY


def check_for(p: Plan, q: dict) -> dict:
    """How to score a plan's result: the plan says where its answer is."""
    first = p.group_columns[0] if p.group_columns else None
    if q["kind"] == "number":
        return {"kind": "number", "key": p.answer, "tolerance": q.get("tolerance", TOLERANCE)}
    if q["kind"] == "ranking":
        return {"kind": "ranking", "column": first, "top": q.get("top_n", 1)}
    return {"kind": "table", "key": first, "column": p.answer}


def eval_part(profile: str | None, planner_profile: str | None, run_id: str,
              only: list[str] | None = None) -> list[dict]:
    gold = json.loads(GOLD.read_text())
    unsure = [q for q in load_questions() if q["kind"] != "refusal"
              and (q["id"] in only if only else plan(q["question"]).unsure)]
    print(f"\nPart eval: {len(unsure)} answerable questions the rules are unsure about\n")
    print(f"{'q':4} {'ok':3} {'why unsure':18} {'plan tok':>8} {'analyst tok':>11} {'fixes':5}  detail")
    rows = []
    for q in unsure:
        started = time.monotonic()
        r = retrieve(q["question"])
        try:
            p = make_plan(q["question"], retrieval=r, profile=planner_profile, run_id=f"{run_id}-{q['id']}")
        except ModelError as e:
            print(f"{q['id']:4} ERR  planner call failed: {e}")
            continue
        row = {"question_id": q["id"], "plan": p.__dict__ | {"changes": []}, "correct": False}
        if p.refusal or p.failed:
            detail = f"REFUSED: {p.refusal}" if p.refusal else f"no valid plan: {p.failed}"
            analyst_tok, fixes = 0, 0
        else:
            task = AnalystTask(question=q["question"], steps=p.steps, tables=p.tables,
                               output=p.output, rules=r.rules, definitions=p.definitions)
            try:
                out = run_analyst(task, profile=profile, run_id=f"{run_id}-{q['id']}")
            except ModelError as e:
                print(f"{q['id']:4} ERR  analyst call failed: {e}")
                continue
            ok, detail = (score(out.result, check_for(p, q), gold[q["id"]]) if out.status == "ok"
                          else (False, out.reason))
            row["correct"], analyst_tok, fixes = ok, out.input_tokens, out.fixes
            row["attempts"] = [a.code for a in out.attempts]
        row.update(detail=detail, seconds=round(time.monotonic() - started, 1))
        print(f"{q['id']:4} {'yes' if row['correct'] else 'NO':3} {','.join(p.unsure)[:18]:18} "
              f"{p.input_tokens:8} {analyst_tok:11} {fixes:5}  {detail[:110]}")
        rows.append(row)
    print(f"\neval: {sum(r['correct'] for r in rows)}/{len(rows)} correct  |  planner tokens in "
          f"{sum(r['plan']['input_tokens'] for r in rows):,}  |  planner calls "
          f"{sum(r['plan']['calls'] for r in rows)}")
    return rows


def tricky_part(planner_profile: str | None, run_id: str) -> list[dict]:
    questions = [q for q in yaml.safe_load(TRICKY.read_text())["questions"] if plan(q["question"]).unsure]
    print(f"\nPart tricky: {len(questions)} phrasings the rules are unsure about (plans only)\n")
    rows = []
    for q in questions:
        try:
            p = make_plan(q["question"], profile=planner_profile, run_id=f"{run_id}-{q['id']}")
        except ModelError as e:
            print(f"{q['id']:4} ERR  {e}")
            continue
        if q.get("not_in_data"):
            ok, want = bool(p.refusal), "refuse"
        else:
            ok, want = (not p.refusal and not p.failed and set(q["tables"]) <= set(p.tables),
                        ", ".join(q["tables"]))
        got = (f"REFUSED: {p.refusal}" if p.refusal else f"FAILED: {p.failed}" if p.failed
               else f"{', '.join(p.tables)} | {p.answer} | {p.definitions}")
        print(f"{q['id']:4} {'yes' if ok else 'NO':3} want {want:28} got {got[:90]}")
        rows.append({"question_id": q["id"], "ok": ok, "plan": p.__dict__ | {"changes": []}})
    print(f"\ntricky: {sum(r['ok'] for r in rows)}/{len(rows)} right  |  planner tokens in "
          f"{sum(r['plan']['input_tokens'] for r in rows):,}")
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--part", choices=["eval", "tricky", "both"], default="both")
    ap.add_argument("--profile", help="model profile from config/models.yaml (both agents)")
    ap.add_argument("--planner-profile", help="a different profile for the Planner only")
    ap.add_argument("--only", help="comma-separated eval question ids, planned or not (e.g. q22)")
    args = ap.parse_args()
    planner_profile = args.planner_profile or args.profile
    s, a = resolve("planner", planner_profile), resolve("analyst", args.profile)
    run_id = datetime.now().strftime("planner-%Y%m%d-%H%M%S")
    print(f"Planner on {s.provider}/{s.model}, Analyst on {a.provider}/{a.model}")
    saved = {"planner_model": f"{s.provider}/{s.model}", "analyst_model": f"{a.provider}/{a.model}"}
    RUNS.mkdir(exist_ok=True)
    path = RUNS / f"{run_id}.json"

    def save() -> None:   # after each part: a crash must not lose what already ran (2.5)
        path.write_text(json.dumps(saved, indent=2, default=str))

    if args.part in ("eval", "both"):
        saved["eval"] = eval_part(args.profile, planner_profile, run_id,
                                  args.only.split(",") if args.only else None)
        save()
    if args.part in ("tricky", "both"):
        saved["tricky"] = tricky_part(planner_profile, run_id)
        save()
    print(f"details: {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
