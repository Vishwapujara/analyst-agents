"""Measure the Analyst alone (step 2.2): accuracy and tokens side by side.

    uv run python -m evals.analyst_check                    # all plans, default profile
    uv run python -m evals.analyst_check --only q01,q03     # some of them
    uv run python -m evals.analyst_check --profile fast     # another model (config/models.yaml)
    uv run python -m evals.analyst_check --modules classifier   # data rules picked by the rules layer
    RULES=off uv run python -m evals.analyst_check --modules classifier   # no rules layer at all
    uv run python -m evals.analyst_check --plan none        # no plan: question + Retriever only (2.5)
    uv run python -m evals.analyst_check --plan rules       # the rule-based planner (2.5)
    uv run python -m evals.analyst_check --only q01 --record tests/fixtures/llm/analyst
                                                            # save the model's replies for replay tests

Runs each hand-written plan (evals/analyst_plans.yaml) through the real
Analyst, model and sandbox, scores the result against the gold answer, and
prints one row per question. Everything (code, sandbox output, tokens) is
saved to runs/ (git-ignored) so a wrong answer can be inspected afterwards.
"""

import argparse
import json
import time
from contextlib import nullcontext
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import yaml

from agents.analyst import AnalystResult, AnalystTask, run_analyst
from agents.planner import plan as rules_plan
from agents.retriever import retrieve
from agents.model_layer import ModelError, resolve
from agents.model_layer.replay import recordings
from rules import prompts, switch

ROOT = Path(__file__).resolve().parents[1]
PLANS = Path(__file__).with_name("analyst_plans.yaml")
GOLD = Path(__file__).with_name("gold_answers.json")
QUESTIONS = Path(__file__).with_name("questions.yaml")
RUNS = ROOT / "runs"
TOLERANCE = 0.005   # 0.5% relative, as for the full eval


def load_tasks() -> dict[str, tuple[AnalystTask, dict]]:
    plans = yaml.safe_load(PLANS.read_text())["plans"]
    questions = {q["id"]: q for q in yaml.safe_load(QUESTIONS.read_text())["questions"]}
    tasks = {}
    for qid, p in plans.items():
        task = AnalystTask(question=questions[qid]["question"], steps=p["steps"],
                           tables=p["tables"], output=p.get("output", ""),
                           rules=p.get("rules", []), definitions=p.get("definitions", []))
        tasks[qid] = (task, p["check"])
    return tasks


def answer_contract(check: dict) -> str:
    """Only the name of the answer, nothing about the method: the no-plan
    test must not leak the plan through the output line (2.5). The plans'
    own output lines do ("customers_both_years" says: intersect)."""
    if check["kind"] == "number":
        return f"a dict with key {check['key']} (plus any other numbers you want to show)"
    return (f"a DataFrame with a column {check['column']}, best first "
            f"(plus any other columns you want to show)")


def without_plan(task: AnalystTask, check: dict) -> AnalystTask:
    """What the Analyst gets with no Planner: the question, the Retriever's
    tables, rules and candidate definitions, and the answer's name."""
    r = retrieve(task.question)
    return AnalystTask(question=task.question, steps=[], tables=r.tables,
                       output=answer_contract(check), rules=r.rules, definitions=r.definitions)


def with_rules_plan(task: AnalystTask, check: dict) -> tuple[AnalystTask, dict, str]:
    """The rule-based plan (2.5). The plan says where its answer is, so the
    score reads that key or column. An unsure plan is not used: the Analyst
    gets no plan (what would happen without a model Planner)."""
    p = rules_plan(task.question)
    if p.unsure:
        t = without_plan(task, check)
        return t, check, f"plan unsure ({', '.join(p.unsure)})"
    r = retrieve(task.question)
    t = AnalystTask(question=task.question, steps=p.steps, tables=p.tables or r.tables,
                    output=p.output, rules=r.rules, definitions=p.definitions)
    scored = dict(check)
    if check["kind"] == "number":
        scored["key"] = p.answer
    else:
        scored["column"] = p.group_columns[0] if p.group_columns else check["column"]
    return t, scored, ""


def _column(result: dict, name: str) -> list:
    if result.get("type") != "dataframe" or name not in result["columns"]:
        raise KeyError(f"no column {name!r} in the result")
    i = result["columns"].index(name)
    return [row[i] for row in result["rows"]]


def answer_value(result: dict | None, key: str):
    """The number the check looks at, from a dict, a scalar or a 1-row DataFrame."""
    if result is None:
        raise KeyError("no result")
    if result.get("type") == "scalar":
        return result["value"]
    if result.get("type") == "json" and isinstance(result["value"], dict):
        return result["value"][key]
    if result.get("type") == "dataframe" and result["shape"][0] == 1:
        return _column(result, key)[0]
    raise KeyError(f"can't find {key!r} in a {result.get('type')} result")


def _same_key(got, want: str) -> bool:
    got = str(got)
    if got.endswith(".0"):
        got = got[:-2]          # 18102.0 -> 18102
    if len(want) == 7 and want[4] == "-":
        return got[:7] == want  # months: '2011-11' matches '2011-11-01T00:00:00'
    return got == want


def score(result: dict | None, check: dict, gold: dict) -> tuple[bool, str]:
    try:
        if check["kind"] == "number":
            got, want = float(answer_value(result, check["key"])), float(gold["value"])
            err = abs(got - want) / abs(want)
            # a question's own tolerance wins: counts are exact (tolerance: 0). Until
            # 2.5 every number got 0.5%, so 3,814 products passed for 3,815
            tolerance = check.get("tolerance", TOLERANCE)
            return err <= tolerance, f"{got:,.2f} vs {want:,.2f} ({err:.2%} off)"
        if check["kind"] == "table":   # every gold row: same key, value within tolerance (2.5)
            keys, values = _column(result, check["key"]), _column(result, check["column"])
            got = {str(k): v for k, v in zip(keys, values)}
            misses = []
            for row in gold["rows"]:
                key = next((k for k in got if _same_key(k, str(row[0]))), None)
                want = float(row[-1])
                if key is None or got[key] is None or abs(float(got[key]) - want) > TOLERANCE * abs(want):
                    misses.append(f"{row[0]}: {got.get(key) if key else 'missing'} vs {want:g}")
            return not misses, (f"{len(gold['rows'])} rows match" if not misses
                                else f"{len(misses)} of {len(gold['rows'])} rows off: {misses[:3]}")
        top = check.get("top", 1)
        got = _column(result, check["column"])[:top]
        want = [item["key"] for item in gold["items"][:top]]
        ok = len(got) == top and all(_same_key(g, w) for g, w in zip(got, want))
        return ok, f"{[str(g) for g in got]} vs {want}"
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as e:
        return False, f"can't score: {e}"


def _attempt_json(a) -> dict:
    d = asdict(a)
    d["problem"] = asdict(a.problem) if a.problem else None
    return d


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", help="comma-separated question ids")
    ap.add_argument("--profile", help="model profile from config/models.yaml")
    ap.add_argument("--record", metavar="DIR", help="save the model's replies here for replay tests")
    ap.add_argument("--modules", choices=["plan", "classifier"], default="plan",
                    help="data rules from the hand-written plan, or picked by the classifier (2.3)")
    ap.add_argument("--plan", choices=["hand", "none", "rules"], default="hand",
                    help="hand-written plans; none: the Analyst plans itself; rules: the rule-based planner (2.5)")
    args = ap.parse_args()

    settings = resolve("analyst", args.profile)
    tasks = load_tasks()
    if args.only:
        tasks = {q: tasks[q] for q in args.only.split(",")}
    notes = {}
    if args.plan == "none":
        tasks = {q: (without_plan(t, c), c) for q, (t, c) in tasks.items()}
    elif args.plan == "rules":
        planned = {q: with_rules_plan(t, c) for q, (t, c) in tasks.items()}
        tasks = {q: (t, c) for q, (t, c, _) in planned.items()}
        notes = {q: n for q, (_, _, n) in planned.items() if n}
    elif args.modules == "classifier":
        for task, _ in tasks.values():
            task.rules = prompts.modules_for_question(task.question)
    gold = json.loads(GOLD.read_text())
    run_id = datetime.now().strftime("analyst-%Y%m%d-%H%M%S")

    rules = "on" if switch.enabled() else "OFF"
    print(f"Analyst on {settings.provider}/{settings.model}, {len(tasks)} questions, "
          f"plan {args.plan}, modules from {'retriever' if args.plan == 'none' else args.modules}, rules {rules}\n")
    print(f"{'q':4} {'ok':3} {'fixes':5} {'in tok':>7} {'out tok':>7} {'max in':>7} {'secs':>5}  detail")
    rows, saved = [], []
    for qid, (task, check) in tasks.items():
        started = time.monotonic()
        try:
            with recordings(args.record, mode="record") if args.record else nullcontext():
                out: AnalystResult = run_analyst(task, profile=args.profile, run_id=f"{run_id}-{qid}")
        except ModelError as e:
            print(f"{qid:4} ERR  model call failed: {e}")
            continue
        secs = time.monotonic() - started
        ok, detail = score(out.result, check, gold[qid]) if out.status == "ok" else (False, out.reason)
        if qid in notes:
            detail = f"[{notes[qid]}] {detail}"
        biggest = max(a.input_tokens for a in out.attempts)
        print(f"{qid:4} {'yes' if ok else 'NO':3} {out.fixes:5} {out.input_tokens:7} "
              f"{out.output_tokens:7} {biggest:7} {secs:5.1f}  {detail}")
        rows.append((ok, out, secs))
        saved.append({"question_id": qid, "correct": ok, "detail": detail, "status": out.status,
                      "reason": out.reason, "seconds": round(secs, 1),
                      "attempts": [_attempt_json(a) for a in out.attempts]})

    if rows:
        correct = sum(ok for ok, _, _ in rows)
        calls = sum(len(o.attempts) for _, o, _ in rows)
        print(f"\ncorrect {correct}/{len(rows)}  |  model calls {calls} "
              f"(fixes {sum(o.fixes for _, o, _ in rows)})  |  "
              f"tokens in {sum(o.input_tokens for _, o, _ in rows):,} / "
              f"out {sum(o.output_tokens for _, o, _ in rows):,}  |  "
              f"cost ${sum(o.cost_usd for _, o, _ in rows):.4f}  |  "
              f"time {sum(s for _, _, s in rows):.0f} s")
        RUNS.mkdir(exist_ok=True)
        path = RUNS / f"{run_id}.json"
        path.write_text(json.dumps({"model": f"{settings.provider}/{settings.model}",
                                    "modules": args.modules, "plan": args.plan, "rules": rules,
                                    "results": saved}, indent=2, default=str))
        print(f"details: {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
