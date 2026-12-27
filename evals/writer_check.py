"""Reports for every correct analysis in the Reviewer's exam (step 2.7).

    uv run python -m evals.writer_check          # the Writer model runs on local Ollama (free)

For each approved case: run its frozen code, write the report, and check
  - who wrote the sentence: template (0 tokens), model, or fallback
  - the number check passes on the sentence (NFR-1)
  - every section is there; a chart where the rules say one belongs
Reports are saved to runs/writer-<time>/<case>/ to read by eye.
"""

import argparse
from collections import Counter
from datetime import datetime

from agents.planner import Plan
from agents.writer import ReportInput
from agents.writer.agent import write
from agents.writer.number_check import unsupported
from agents.writer.report import chart_spec
from evals.analyst_check import RUNS
from evals.reviewer_check import load_cases, run_case
from mcp_servers.storage import store

SECTIONS = ["**Answer:**", "## Result", "## How it was calculated", "## Code"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", help="comma-separated case ids")
    args = ap.parse_args()

    out = RUNS / f"writer-{datetime.now():%Y%m%d-%H%M%S}"
    by, problems, tokens = Counter(), [], 0
    cases = [c for c in load_cases(args.only) if c["expect"] == "approve"]
    for c in cases:
        result, error = run_case(c)
        if error:
            problems.append((c["id"], f"did not run: {error}"))
            continue
        plan = Plan(c["question"], **c["plan"])
        report, w = write(ReportInput(c["question"], plan, c["code"], result), run_id=out.name)
        by[w.sentence_by] += 1
        tokens += w.input_tokens
        bad = unsupported(report.sentence, plan, result, c["question"])
        missing = [s for s in SECTIONS if s not in report.markdown]
        chart_ok = (report.chart is not None) == (chart_spec(plan, result) is not None)
        for what, failed in [(f"numbers not in the result: {bad}", bad), (f"missing sections {missing}", missing),
                             ("chart rule broken", not chart_ok)]:
            if failed:
                problems.append((c["id"], what))
        store.save_report(c["id"].replace("_", "-"), report.files, root=out)
        print(f"{c['id']:18} {w.sentence_by:8} {report.sentence[:110]}", flush=True)

    print(f"\nSentences: {dict(by)} of {len(cases)}  |  Writer model tokens in: {tokens:,}")
    print(f"Problems: {len(problems)}" + "".join(f"\n  {i}: {p}" for i, p in problems))
    print(f"Reports: {out.relative_to(RUNS.parent)}/")


if __name__ == "__main__":
    main()
