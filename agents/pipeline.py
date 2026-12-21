"""One question, start to finish (step 2.5): every agent connected.

    a = answer("What was total revenue in the UK in 2011?")
    a.status       'done'            done | cant_answer | failed  (the 3 endings, design 0.3)
    a.result       {'type': 'json', 'value': {'net_revenue': 7590460.61, ...}}
    a.plan.source  'rules'           or 'model' when the rules were unsure
    a.stages       [Stage('classify', ...), Stage('retrieve', ...), ...]   the trace

The flow (docs/design.md 0.3; Reviewer and Writer come in 2.6 and 2.7):

  classify ── clearly unanswerable? ──────────────────────────► can't answer (0 model calls)
     │
  retrieve: tables, data rules, candidate definitions (rules + catalog search)
     │       after-check: every name exists
  plan: rule-based; the model Planner only when the rules are unsure
     │       the plan may refuse (names the missing data) ───► can't answer
     │       no valid plan after 1 retry ────────────────────► failed
  analyze: the Analyst writes code, the sandbox runs it, up to 3 fixes
     │       no working code ─────────────────────────────────► failed
     ▼
   done (with the plan's assumptions, e.g. "December 2011 is partial")

This is a plain function on purpose: no queue, no checkpoints, no retries of
whole stages. Those are infrastructure (Phase 4), and would hide the logic.
"""

import time
from dataclasses import dataclass, field
from typing import Callable

from agents.analyst import AnalystResult, AnalystTask, run_analyst
from agents.model_layer import complete
from agents.planner import Plan, make_plan
from agents.retriever import Retrieval, check_retrieval, retrieve
from mcp_servers.sandbox import runner
from rules.classifier import Classification, classify


@dataclass
class Stage:
    name: str           # classify | retrieve | plan | analyze
    ms: int
    detail: str         # one line for the trace


@dataclass
class Answer:
    question: str
    status: str = "done"                  # done | cant_answer | failed
    reason: str | None = None             # why it can't be answered, or why it failed
    refusal_key: str | None = None        # dictionary 'unanswerable' key, for an early exit
    classification: Classification | None = None
    retrieval: Retrieval | None = None
    plan: Plan | None = None
    analysis: AnalystResult | None = None
    stages: list[Stage] = field(default_factory=list)

    @property
    def result(self) -> dict | None:
        return self.analysis.result if self.analysis else None

    @property
    def assumptions(self) -> list[str]:
        return self.plan.assumptions if self.plan else []

    @property
    def model_calls(self) -> int:
        return (self.plan.calls if self.plan else 0) + (len(self.analysis.attempts) if self.analysis else 0)

    @property
    def input_tokens(self) -> int:
        return (self.plan.input_tokens if self.plan else 0) + (self.analysis.input_tokens if self.analysis else 0)

    @property
    def output_tokens(self) -> int:
        return (self.plan.output_tokens if self.plan else 0) + (self.analysis.output_tokens if self.analysis else 0)


def _timed(a: Answer, name: str, started: float, detail: str) -> None:
    a.stages.append(Stage(name, int((time.monotonic() - started) * 1000), detail))


def answer(question: str, *, model: Callable = complete,
           run_code: Callable = runner.run, profile: str | None = None,
           run_id: str | None = None) -> Answer:
    a = Answer(question)

    t = time.monotonic()
    a.classification = c = classify(question)
    if c.early_exit:
        a.status, a.reason, a.refusal_key = "cant_answer", c.early_exit.message, c.early_exit.reason
        _timed(a, "classify", t, f"early exit: {c.early_exit.reason} ({', '.join(c.early_exit.matched)})")
        return a
    _timed(a, "classify", t, f"tags {c.tags}")

    t = time.monotonic()
    a.retrieval = r = retrieve(question)
    failed = [f"{x.name}: {x.message}" for x in check_retrieval(r) if not x.passed]
    _timed(a, "retrieve", t, f"tables {r.tables}" + (f", unsure {r.unsure}" if r.unsure else "")
           + (f", checks failed {failed}" if failed else ""))

    t = time.monotonic()
    a.plan = p = make_plan(question, retrieval=r, model=model, profile=profile, run_id=run_id)
    who = "rules" if p.source == "rules" else f"model (rules unsure: {', '.join(p.unsure)})"
    if p.refusal:
        a.status, a.reason = "cant_answer", f"The data has no {p.refusal}."
        _timed(a, "plan", t, f"{who}: refused, missing {p.refusal}")
        return a
    if p.failed:
        a.status, a.reason = "failed", f"no valid plan: {p.failed}"
        _timed(a, "plan", t, f"{who}: failed: {p.failed}")
        return a
    _timed(a, "plan", t, f"{who}: answer {p.answer}, {len(p.steps)} steps")

    t = time.monotonic()
    task = AnalystTask(question=question, steps=p.steps, tables=p.tables or r.tables,
                       output=p.output, rules=r.rules, definitions=p.definitions)
    a.analysis = out = run_analyst(task, model=model, run_code=run_code, profile=profile, run_id=run_id)
    _timed(a, "analyze", t, f"{out.status}, {len(out.attempts)} calls, {out.fixes} fixes")
    if out.status != "ok":
        a.status, a.reason = "failed", out.reason
    return a
