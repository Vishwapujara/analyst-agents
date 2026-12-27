"""Per-agent tests by replay (step 2.11): one agent, its saved inputs, scored.

    uv run python -m evals.agent_check --agent analyst            # replay the Analyst's saved tasks
    uv run python -m evals.agent_check --agent planner --only q03,q20
    uv run python -m evals.agent_check --promote runs/eval-.../baseline-rules-on.json

Each question's saved input (evals/baseline/rules-on.json, recorded by the
eval runner) goes into the agent; its new output is scored against the GOLD
answer, and compared by meaning with the saved output to spot regressions:

    retriever  the expected tables found, its after-checks pass (no model)
    planner    an answerable question gets a plan, a refusal is refused; for a
               question answered correctly before, the same metric, filters,
               grouping and answer key ("changed" otherwise: the Analyst's
               replay or the smoke test then shows whether it matters)
    analyst    the result matches the gold answer (within tolerance)
    reviewer   approves what was correct before, rejects what wasn't
               (the planted-bug exam is evals/reviewer_check.py)
    writer     every number in the sentence comes from the result; every
               section is there

Which tests to run for a change: evals/which_tests.py.
"""

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from agents.analyst import AnalystTask, run_analyst
from agents.model_layer import ModelError, call_log
from agents.planner import make_plan
from agents.retriever import Retrieval, check_retrieval, retrieve
from agents.reviewer import Review, review
from agents.writer import ReportInput
from agents.writer.agent import write
from agents.writer.number_check import unsupported
from evals import baseline as bl
from evals.analyst_check import GOLD, ROOT, RUNS, score
from evals.gold import load_questions
from evals.planner_check import check_for
from evals.retriever_check import judge as judge_retrieval
from evals.writer_check import SECTIONS


def check_retriever(q, entry, gold, run_id, profile):
    r = retrieve(q["question"])
    j = judge_retrieval(q, r)
    failed = [c.name for c in check_retrieval(r) if not c.passed]
    out = {"tables": r.tables, "rules": r.rules, "definitions": r.definitions, "unsure": r.unsure}
    ok = j["ok"] and not failed
    return ok, f"tables {r.tables}" + (f", checks failed {failed}" if failed else ""), out


def check_planner(q, entry, gold, run_id, profile):
    saved = entry["agents"]["planner"]["input"]["retrieval"]
    r = Retrieval(q["question"], **{k: v for k, v in saved.items() if k in Retrieval.__dataclass_fields__})
    p = make_plan(q["question"], retrieval=r, profile=profile, run_id=run_id)
    out = bl.plan_dict(p)
    if q["kind"] == "refusal":
        return bool(p.refusal), f"refused: {p.refusal}" if p.refusal else "ANSWERED a refusal", out
    if p.refusal or p.failed:
        return False, f"no plan: {p.refusal or p.failed}", out
    before = bl.meaning("planner", entry["agents"]["planner"]["output"])
    now = bl.meaning("planner", out)
    if entry["correct"] and now != before:
        diff = [k for k in now if now[k] != before[k]]
        return None, f"changed {diff}: replay the Analyst to see if it matters", out
    return True, f"{p.source}: {p.metric or p.answer}", out


def check_analyst(q, entry, gold, run_id, profile):
    task = AnalystTask(**entry["agents"]["analyst"]["input"])
    out = run_analyst(task, profile=profile, run_id=run_id)
    new = {"status": out.status, "code": out.code, "result": out.result}
    if out.status != "ok":
        return False, f"failed: {out.reason}", new
    plan = bl.plan_from(entry["agents"]["planner"]["output"])
    ok, detail = score(out.result, check_for(plan, q), gold)
    return ok, detail, new


def check_reviewer(q, entry, gold, run_id, profile):
    i = entry["agents"]["reviewer"]["input"]
    v = review(Review(i["question"], bl.plan_from(i["plan"]), i["code"] or "", i["result"]),
               profile=profile, run_id=run_id)
    want = "approve" if entry["correct"] else "reject"
    out = {"verdict": v.verdict, "cause": v.cause, "by": v.source}
    return v.verdict == want, f"{v.verdict} (want {want})" + (f": {v.reason[:80]}" if v.reason else ""), out


def check_writer(q, entry, gold, run_id, profile):
    i = entry["agents"]["writer"]["input"]
    plan = bl.plan_from(i["plan"])
    report, w = write(ReportInput(i["question"], plan, i["code"] or "", i["result"], notes=i["notes"]),
                      profile=profile, run_id=run_id)
    bad = unsupported(report.sentence, plan, i["result"], i["question"])
    missing = [s for s in SECTIONS if s not in report.markdown]
    out = {"sentence": report.sentence, "by": w.sentence_by}
    ok = not bad and not missing
    return ok, (f"{w.sentence_by}: {report.sentence[:80]}" if ok
                else f"unsupported {bad}, missing sections {missing}"), out


CHECKS = {"retriever": check_retriever, "planner": check_planner, "analyst": check_analyst,
          "reviewer": check_reviewer, "writer": check_writer}


def run(agent: str, base: dict, only: list[str] | None, profile: str | None, stamp: str) -> list[dict]:
    questions = {q["id"]: q for q in load_questions()}
    gold = json.loads(GOLD.read_text())
    rows = []
    print(f"{'q':4} {'ok':7} {'vs baseline':12} {'tokens':>6}  detail")
    for qid, entry in base["questions"].items():
        if (only and qid not in only) or agent not in entry.get("agents", {}):
            continue
        run_id = f"{stamp}-{qid}"
        started = time.monotonic()
        try:
            ok, detail, out = CHECKS[agent](questions[qid], entry, gold[qid], run_id, profile)
        except ModelError as e:
            ok, detail, out = False, f"model error: {e}", None
        same = bl.meaning(agent, out) == bl.meaning(agent, entry["agents"][agent]["output"])
        vs = ("same" if same else "REGRESSED" if entry["correct"] and ok is False
              else "fixed" if not entry["correct"] and ok else "changed")
        tokens = sum(c.input_tokens + c.output_tokens for c in call_log.for_run(run_id))
        shown = {True: "yes", False: "NO", None: "changed"}[ok]
        print(f"{qid:4} {shown:7} {vs:12} {tokens:6}  {detail[:100]}")
        rows.append({"question_id": qid, "ok": ok, "vs_baseline": vs, "detail": detail, "output": out,
                     "tokens": tokens, "seconds": round(time.monotonic() - started, 1)})
    return rows


def promote_file(path: Path, target: Path = bl.BASELINE) -> None:
    new = json.loads(path.read_text())
    old = bl.load(target) if target.exists() else None
    merged, replaced, kept = bl.promote(new, old)
    changed = bl.changed_agents(new, old, replaced) if old else bl.AGENTS
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(merged, indent=1, default=str) + "\n")
    print(f"baseline {target.relative_to(ROOT)}: {len(replaced)} questions replaced, "
          f"{len(kept)} kept (the new run was less correct: {kept or 'none'})")
    if changed and old:
        first = changed[0]
        print(f"outputs changed for: {changed}. Saved inputs of {bl.after(first) or 'no agent'} "
              f"came from the old outputs: rerun their checks.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--agent", choices=list(CHECKS))
    ap.add_argument("--only", help="comma-separated question ids")
    ap.add_argument("--profile")
    ap.add_argument("--baseline", type=Path, default=bl.BASELINE)
    ap.add_argument("--promote", type=Path, help="merge an eval run's baseline file into the baseline")
    args = ap.parse_args()
    if args.promote:
        return promote_file(args.promote, args.baseline)
    if not args.agent:
        ap.error("--agent or --promote")
    base = bl.load(args.baseline)
    stamp = datetime.now().strftime(f"agent-{args.agent}-%Y%m%d-%H%M%S")
    print(f"Replaying {args.agent} on {args.baseline.relative_to(ROOT)} (made from {base['made_from']})\n")
    rows = run(args.agent, base, args.only.split(",") if args.only else None, args.profile, stamp)
    graded = [r for r in rows if r["ok"] is not None]
    regressed = [r["question_id"] for r in rows if r["vs_baseline"] == "REGRESSED"]
    print(f"\n{args.agent}: {sum(r['ok'] is True for r in rows)}/{len(graded)} correct"
          f"  |  changed {sum(r['ok'] is None for r in rows)}  |  regressions {regressed or 0}"
          f"  |  tokens {sum(r['tokens'] for r in rows):,}")
    RUNS.mkdir(exist_ok=True)
    (RUNS / f"{stamp}.json").write_text(json.dumps(rows, indent=2, default=str))


if __name__ == "__main__":
    main()
