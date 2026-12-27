"""Would the Reviewer catch it? (step 2.6)

    uv run python -m evals.reviewer_check            # rules only (no model calls)
    uv run python -m evals.reviewer_check --model    # + the Reviewer model (Groq key)
    uv run python -m evals.reviewer_check --only p_weather,r_q20

Runs every case in evals/reviewer_cases.yaml through the sandbox, then through
the checks, and scores the verdict against `expect`:
  caught         a bad analysis rejected
  missed         a bad analysis approved (the dangerous kind)
  false reject   a good analysis rejected (costs a send-back and tokens)
  cause right    a caught case sent to the right stage (analysis or plan)
With --model, results are saved to runs/reviewer-*.json after every case.
"""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import yaml

from agents.analyst.checks import check_result, problem_before_run
from agents.planner import Plan
from agents.reviewer import Review, review, review_rules
from evals.analyst_check import RUNS
from rules.checks import first_failure
from mcp_servers.sandbox import runner

CASES = Path(__file__).with_name("reviewer_cases.yaml")


def load_cases(only: str | None = None) -> list[dict]:
    cases = yaml.safe_load(CASES.read_text())["cases"]
    if only:
        cases = [c for c in cases if c["id"] in only.split(",")]
    return cases


def run_case(case: dict) -> tuple[dict | None, str | None]:
    """The sandbox result, and the run's error if it didn't run."""
    run = runner.run(case["code"])
    if run.status != "ok":
        return None, f"{run.status}: {run.message}"
    return run.result, None


def review_for(case: dict, result: dict | None) -> Review:
    plan = Plan(case["question"], **case["plan"])
    return Review(case["question"], plan, case["code"], result)


def rules_verdict(case: dict, result: dict | None) -> tuple[str, str | None]:
    """The Analyst's after-run checks (2.2-2.5), then the Reviewer's rules (2.6):
    reject on the first problem, naming the check that found it."""
    problem = check_result(result)
    if problem:
        return "reject", f"[analyst] {problem}"
    failed = first_failure(review_rules(review_for(case, result)))
    if failed:
        return "reject", f"[{failed.name}] {failed.message}"
    return "approve", None




def report(rows: list[dict]) -> None:
    bad = [r for r in rows if r["expect"] == "reject"]
    good = [r for r in rows if r["expect"] == "approve"]
    caught = [r for r in bad if r["verdict"] == "reject"]
    false = [r for r in good if r["verdict"] == "reject"]
    unusable = [r for r in rows if r["verdict"] == "failed"]
    # Cause is the Reviewer's routing: only count the ones the Reviewer decided
    # (the Analyst's own checks make it fix its code, whatever the plan said).
    routed = [r for r in caught if r["by"] in ("rules", "model")]
    right_cause = [r for r in routed if r["cause"] == r["expect_cause"]]
    print(f"\nBad analyses caught: {len(caught)}/{len(bad)}"
          f"   (by the Reviewer: {len(routed)}, cause right: {len(right_cause)}/{len(routed)})")
    print(f"Good analyses wrongly rejected: {len(false)}/{len(good)}")
    if unusable:
        print(f"No valid verdict: {len(unusable)}")
    calls = sum(r["calls"] for r in rows)
    if calls:
        print(f"Model calls: {calls}, tokens in {sum(r['input_tokens'] for r in rows):,}, "
              f"out {sum(r['output_tokens'] for r in rows):,}")
    for r in bad:
        mark = "caught" if r["verdict"] == "reject" else "MISSED"
        cause = "" if r["verdict"] != "reject" else ("" if r["cause"] == r["expect_cause"]
                                                     else f" (cause {r['cause']}, want {r['expect_cause']})")
        print(f"  {mark:7} {r['id']:28} {r['by']:6} {(r['reason'] or r['why'])[:70]}{cause}")
    for r in false + [r for r in unusable if r not in false]:
        print(f"  {r['verdict'].upper():7} {r['id']:28} {r['by']:6} {(r['reason'] or '')[:90]}")
    noted = [r for r in rows if r.get("notes")]
    for r in noted:
        print(f"  notes   {r['id']:28} {'; '.join(r['notes'])[:90]}")
    held = [r for r in rows if r["id"].startswith("h_")]
    if held:
        ok = [r for r in held if r["verdict"] == r["expect"]]
        print(f"\nHeld-out cases (written after the fixes): {len(ok)}/{len(held)} right")


def judge_case(case: dict, use_model: bool, run_id: str | None) -> dict:
    row = {"id": case["id"], "expect": case["expect"], "expect_cause": case.get("cause"),
           "why": case["why"], "calls": 0, "input_tokens": 0, "output_tokens": 0}
    # The Analyst's own checks come first: code that fails them never reaches
    # the Reviewer (the Analyst fixes it itself, no send-back needed).
    before, _ = problem_before_run(case["code"], rules_on=True)
    if before:
        return row | {"verdict": "reject", "cause": "analysis", "by": "analyst", "reason": before.details}
    result, error = run_case(case)
    if error:
        return row | {"verdict": "reject", "cause": "analysis", "by": "run", "reason": f"did not run: {error}"}
    problem = check_result(result)
    if problem:
        return row | {"verdict": "reject", "cause": "analysis", "by": "analyst", "reason": problem}
    if not use_model:
        verdict, why = rules_verdict(case, result)
        return row | {"verdict": verdict, "cause": "analysis" if why else None, "by": "rules", "reason": why}
    v = review(review_for(case, result), run_id=run_id)
    return row | {"verdict": v.verdict, "cause": v.cause, "by": v.source, "reason": v.reason,
                  "calls": v.calls, "input_tokens": v.input_tokens, "output_tokens": v.output_tokens,
                  "problems": v.problems, "notes": v.notes}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", help="comma-separated case ids")
    ap.add_argument("--model", action="store_true", help="also ask the Reviewer model")
    args = ap.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = RUNS / f"reviewer-{stamp}.json"
    rows = []
    for case in load_cases(args.only):
        t = time.monotonic()
        row = judge_case(case, args.model, f"reviewer-{stamp}" if args.model else None)
        row["seconds"] = round(time.monotonic() - t, 1)
        rows.append(row)
        ok = row["verdict"] == case["expect"] and (case["expect"] == "approve" or row["by"] not in ("rules", "model")
                                                   or row["cause"] == row["expect_cause"])
        print(f"{'ok ' if ok else 'BAD'} {case['id']:28} expect {case['expect']:7} got {row['verdict']:7} "
              f"{row['by']:6} {(row['reason'] or '')[:70]}", flush=True)
        if args.model:
            RUNS.mkdir(exist_ok=True)
            out.write_text(json.dumps({"rows": rows}, indent=1, default=str))
    report(rows)
    if args.model:
        print(f"\nSaved {out.relative_to(RUNS.parent)}")


if __name__ == "__main__":
    main()
