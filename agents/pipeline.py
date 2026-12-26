"""One question, start to finish (step 2.5): every agent connected.

    a = answer("What was total revenue in the UK in 2011?")
    a.status       'done'            done | cant_answer | failed  (the 3 endings, design 0.3)
    a.result       {'type': 'json', 'value': {'net_revenue': 7590460.61, ...}}
    a.plan.source  'rules'           or 'model' when the rules were unsure
    a.stages       [Stage('classify', ...), Stage('retrieve', ...), ...]   the trace

The flow (docs/design.md 0.3; the Writer comes in 2.7):

  classify ── clearly unanswerable? ──────────────────────────► can't answer (0 model calls)
     │
  retrieve: tables, data rules, candidate definitions (rules + catalog search)
     │       after-check: every name exists
  plan: rule-based; the model Planner only when the rules are unsure
     │       the plan may refuse (names the missing data) ───► can't answer
     │       no valid plan after 1 retry ────────────────────► failed
  analyze: the Analyst writes code, the sandbox runs it, up to 3 fixes
     │       no working code ─────────────────────────────────► failed
  review: Reviewer rules, then the Reviewer model (2.6)
     │       reject, cause analysis ──► analyze again, fresh, with the reason
     │       reject, cause plan ──────► the model Planner again, with the reason
     │                                  (it may now refuse ──► can't answer)
     │       at most 2 send-backs in total, then ────────────► failed
     │       no valid verdict ─────────────────────────────────► failed
     ▼
   done (with the plan's assumptions, e.g. "December 2011 is partial",
         and the Reviewer's notes for the report)

Never an unreviewed answer: every way out of the review is approve, failed or
can't answer.

This is a plain function on purpose: no queue, no checkpoints. Those are
infrastructure (Phase 4), and would hide the logic.
"""

import time
from dataclasses import dataclass, field
from typing import Callable

from agents.analyst import AnalystResult, AnalystTask, run_analyst
from agents.model_layer import complete
from agents.planner import Plan, make_plan
from agents.retriever import Retrieval, check_retrieval, retrieve
from agents.reviewer import Review, Verdict, review
from mcp_servers.sandbox import runner
from rules.classifier import Classification, classify


MAX_SEND_BACKS = 2         # NFR-12: in total, to the Analyst and the Planner together


@dataclass
class Stage:
    name: str           # classify | retrieve | plan | analyze | review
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
    plan: Plan | None = None                  # the latest plan
    analysis: AnalystResult | None = None     # the latest analysis
    reviews: list[Verdict] = field(default_factory=list)
    send_backs: int = 0
    replaced: list = field(default_factory=list)   # plans and analyses a send-back replaced (still cost tokens)
    stages: list[Stage] = field(default_factory=list)

    @property
    def result(self) -> dict | None:
        return self.analysis.result if self.analysis else None

    @property
    def assumptions(self) -> list[str]:
        return self.plan.assumptions if self.plan else []

    @property
    def notes(self) -> list[str]:
        """The approving Reviewer's notes: what the report must mention."""
        return self.reviews[-1].notes if self.reviews and self.reviews[-1].verdict == "approve" else []

    def _spent(self) -> list[tuple[int, int, int]]:
        """(calls, input tokens, output tokens) of every plan, analysis and review."""
        out = []
        for x in [*self.replaced, self.plan, self.analysis]:
            if isinstance(x, Plan):
                out.append((x.calls, x.input_tokens, x.output_tokens))
            elif isinstance(x, AnalystResult):
                out.append((len(x.attempts), x.input_tokens, x.output_tokens))
        out += [(v.calls, v.input_tokens, v.output_tokens) for v in self.reviews]
        return out

    @property
    def model_calls(self) -> int:
        return sum(c for c, _, _ in self._spent())

    @property
    def input_tokens(self) -> int:
        return sum(i for _, i, _ in self._spent())

    @property
    def output_tokens(self) -> int:
        return sum(o for _, _, o in self._spent())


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

    # The Reviewer's reason, for whoever redoes the work (only one is set at a time)
    feedback: str | None = None          # for the Planner
    analysis_feedback: str | None = None # for the Analyst
    while True:
        t = time.monotonic()
        if a.plan is None or feedback:   # first plan, or a plan sent back
            rejected = a.plan
            if rejected is not None:     # the old plan and the analysis built on it are retired
                a.replaced += [x for x in (rejected, a.analysis) if x is not None]
                a.analysis = None
            a.plan = p = make_plan(question, retrieval=r, model=model, profile=profile, run_id=run_id,
                                   feedback=feedback, rejected=rejected)
            feedback = None
            who = ("model (sent back)" if rejected is not None else
                   "rules" if p.source == "rules" else f"model (rules unsure: {', '.join(p.unsure)})")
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
        p = a.plan
        if a.analysis is not None:
            a.replaced.append(a.analysis)
        task = AnalystTask(question=question, steps=p.steps, tables=p.tables or r.tables,
                           output=p.output, rules=r.rules, definitions=p.definitions,
                           feedback=analysis_feedback)
        a.analysis = out = run_analyst(task, model=model, run_code=run_code, profile=profile, run_id=run_id)
        _timed(a, "analyze", t, f"{out.status}, {len(out.attempts)} calls, {out.fixes} fixes"
               + (" (sent back)" if analysis_feedback else ""))
        analysis_feedback = None
        if out.status != "ok":
            a.status, a.reason = "failed", out.reason
            return a

        t = time.monotonic()
        v = review(Review(question, p, out.code or "", out.result), model=model,
                   profile=profile, run_id=run_id)
        a.reviews.append(v)
        _timed(a, "review", t, f"{v.source}: {v.verdict}" + (f" ({v.cause}): {v.reason}" if v.cause else ""))
        if v.verdict == "approve":
            return a
        if v.verdict == "failed":
            a.status, a.reason = "failed", f"the Reviewer gave no valid verdict: {v.reason}"
            return a
        if a.send_backs == MAX_SEND_BACKS:
            a.status, a.reason = "failed", (f"still rejected after {MAX_SEND_BACKS} send-backs "
                                            f"({v.cause}): {v.reason}")
            return a
        a.send_backs += 1
        if v.cause == "plan":
            feedback = v.reason
        else:
            analysis_feedback = v.reason
