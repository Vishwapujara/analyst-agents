"""One question, start to finish (steps 2.5-2.8): every agent connected.

    a = answer("What was total revenue in the UK in 2011?")
    a.status       'done'            done | cant_answer | failed  (the 3 endings, design 0.3)
    a.result       {'type': 'json', 'value': {'net_revenue': 7590460.61, ...}}
    a.plan.source  'rules'           or 'model' when the rules were unsure
    a.stages       [Stage('classify', ...), Stage('retrieve', ...), ...]   the trace

The flow (docs/design.md 0.3):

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
  write: the report template filled by code, the answer sentence from a
     │     template or the Writer model (numbers checked), saved per run (2.7)
     ▼
   done: a.report (Markdown + chart), saved under reports/<run_id>/

Never an unreviewed answer: every way out of the review is approve, failed or
can't answer.

Limits on every run (2.8, NFR-12; agents/limits.py): every model call and
sandbox run goes through a Budget that refuses it once the run has used 25
model calls, 40,000 tokens or 10 minutes. A limit ends the run as failed, with
the limit named in a.reason and a.stopped_by. Status updates (a.updates, and
on_status as they happen) say what the run is doing: "planning", "running the
code (run 2)", "sent back to the Analyst (1 of 2): ...".

This is a plain function on purpose: no queue, no checkpoints. Those are
infrastructure (Phase 4), and would hide the logic.
"""

import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from typing import Callable

from agents.analyst import AnalystResult, AnalystTask, run_analyst
from agents.limits import Budget, LimitReached, RunLimits
from agents.model_layer import complete
from agents.planner import Plan, make_plan
from agents.retriever import Retrieval, check_retrieval, retrieve
from agents.reviewer import Review, Verdict, review
from agents.writer import Report, ReportInput
from agents.writer.agent import Writing, write
from mcp_servers.storage import store
from mcp_servers.sandbox import runner
from observability import tracing
from rules import switch
from rules.classifier import Classification, classify


MAX_SEND_BACKS = 2         # NFR-12: in total, to the Analyst and the Planner together


@dataclass
class Stage:
    name: str           # classify | retrieve | plan | analyze | review | write
    ms: int
    detail: str         # one line for the trace


@dataclass
class Status:
    """One status update (2.8): what the run is doing now, for a person watching."""
    stage: str          # a stage name, or the ending: done | cant_answer | failed
    message: str
    seconds: float      # since the run started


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
    run_id: str = ""
    resumed_from: str | None = None       # the checkpoint a retried run started from (4.6c)
    report: Report | None = None
    writing: Writing | None = None
    saved: store.Saved | None = None
    stages: list[Stage] = field(default_factory=list)
    updates: list[Status] = field(default_factory=list)   # status updates, in order (2.8)
    used: dict = field(default_factory=dict)              # model calls, tokens, seconds, code runs
    stopped_by: str | None = None                         # the limit that ended the run, if any
    trace_id: str | None = None                           # the run's trace (2.9), when tracing is on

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
        if self.writing:
            out.append((self.writing.calls, self.writing.input_tokens, self.writing.output_tokens))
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


# --- Checkpoints (4.6c) ----------------------------------------------------------
# A retried run (a crashed worker, a lost lease) resumes from the last finished
# stage instead of paying for the model calls again:
#   "plan"      the accepted plan (classify and retrieve are rules: they rerun for free)
#   "approved"  the plan, code, result and the Reviewer's notes: only the Writer is left
# A checkpoint is plain JSON-ready data, stored with the run (services/orchestrator).
_PLAN_FIELDS = {f.name for f in fields(Plan)} - {"changes"}


def plan_to_dict(p: Plan) -> dict:
    return {k: v for k, v in p.__dict__.items() if k in _PLAN_FIELDS}


def plan_from_dict(d: dict) -> Plan:
    return Plan(**{k: v for k, v in d.items() if k in _PLAN_FIELDS})


def new_run_id() -> str:
    return f"run-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"


def _write_and_save(a: Answer, model: Callable, profile: str | None, save: Callable | None,
                    say: Callable[[str, str], None], code: str, result: dict | None,
                    notes: list[str]) -> None:
    say("write", "writing the report")
    t = time.monotonic()
    with tracing.stage("write") as sp:
        inp = ReportInput(a.question, a.plan, code, result, notes=notes,
                          run={"run_id": a.run_id, "model_calls": a.model_calls,
                               "input_tokens": a.input_tokens, "send_backs": a.send_backs})
        a.report, a.writing = write(inp, model=model, profile=profile, run_id=a.run_id)
        if save is not None:
            a.saved = save(a.run_id, a.report.files)
        tracing.set_attrs(sp, sentence_by=a.writing.sentence_by, problems=a.writing.problems,
                          dropped_notes=a.writing.dropped_notes, chart=a.report.chart is not None,
                          saved=a.saved.location if a.saved else None)
    _timed(a, "write", t, f"sentence by {a.writing.sentence_by}"
           + (f", dropped notes {len(a.writing.dropped_notes)}" if a.writing.dropped_notes else "")
           + (f", saved {a.saved.location}" if a.saved else ""))


def answer(question: str, *, model: Callable = complete,
           run_code: Callable = runner.run, profile: str | None = None,
           run_id: str | None = None, save: Callable | None = store.save_report,
           limits: RunLimits | None = None, on_status: Callable[[Status], None] | None = None,
           clock: Callable[[], float] = time.monotonic, checkpoint: dict | None = None,
           on_checkpoint: Callable[[str, dict], None] | None = None) -> Answer:
    """save=None: write the report but don't store it (tests, evals).
    limits: the run's hard ends (2.8); on_status: called with each status update.
    checkpoint: the last one saved by an earlier attempt of this run, to resume from;
    on_checkpoint(name, data): called when a stage worth saving finishes (4.6c).
    Each run is one trace (2.9) when tracing is set up (observability/tracing.py)."""
    a = Answer(question, run_id=run_id or new_run_id())
    budget = Budget(limits, clock)

    def say(stage: str, message: str) -> None:
        u = Status(stage, message, round(budget.seconds, 1))
        a.updates.append(u)
        if on_status:
            on_status(u)

    # Order matters: the limit is checked first, so a refused call leaves no model span
    guarded_model = budget.guard_model(tracing.traced_model(model))
    guarded_code = budget.guard_code(tracing.traced_code(run_code),
                                     on_run=lambda n: say("analyze", f"running the code (run {n})"))
    with tracing.tracer.start_as_current_span("run") as root:
        a.trace_id = tracing.trace_id(root)
        tracing.set_attrs(root, run_id=a.run_id, question=question, release=tracing.release(),
                          rules="on" if switch.enabled() else "off",
                          limits=asdict(budget.limits))
        try:
            _run(a, say, guarded_model, guarded_code, profile, save, checkpoint, on_checkpoint)
        except LimitReached as e:
            stage = a.updates[-1].stage if a.updates else "classify"
            a.status, a.reason, a.stopped_by = "failed", str(e), e.limit
            a.stages.append(Stage(stage, 0, f"stopped: {e}"))
        a.used = budget.used()
        tracing.set_attrs(root, status=a.status, reason=a.reason, stopped_by=a.stopped_by,
                          send_backs=a.send_backs, **{f"used__{k}": v for k, v in a.used.items()})
        if a.status == "failed":
            root.set_status(tracing.Status(tracing.StatusCode.ERROR, a.reason or "failed"))
    say(a.status, a.reason if a.status != "done" else
        f"done in {a.used['seconds']} s" + (f", report saved to {a.saved.location}" if a.saved else ""))
    return a


def _run(a: Answer, say: Callable[[str, str], None], model: Callable, run_code: Callable,
         profile: str | None, save: Callable | None, checkpoint: dict | None = None,
         on_checkpoint: Callable[[str, dict], None] | None = None) -> None:
    """The flow itself, one span per stage. Every ending sets a.status and
    returns; a limit raises LimitReached."""
    question, run_id = a.question, a.run_id
    saved_point = (checkpoint or {}).get("name")
    keep = on_checkpoint or (lambda name, data: None)
    if saved_point == "approved":     # only the Writer is left
        d = checkpoint["data"]
        a.plan, a.resumed_from = plan_from_dict(d["plan"]), "approved"
        say("resume", "resuming: the analysis was already approved")
        _write_and_save(a, model, profile, save, say, d["code"], d["result"], d.get("notes", []))
        return
    say("classify", "checking the question")
    t = time.monotonic()
    with tracing.stage("classify") as sp:
        a.classification = c = classify(question)
        tracing.set_attrs(sp, question__tags=c.tags,
                          early_exit=c.early_exit.reason if c.early_exit and switch.enabled() else None)
    if c.early_exit and switch.enabled():   # rules off (2.10): no early exit, the Planner decides
        a.status, a.reason, a.refusal_key = "cant_answer", c.early_exit.message, c.early_exit.reason
        _timed(a, "classify", t, f"early exit: {c.early_exit.reason} ({', '.join(c.early_exit.matched)})")
        return
    _timed(a, "classify", t, f"tags {c.tags}" + ("" if switch.enabled() else " (rules off: no early exit)"))

    say("retrieve", "finding the tables and data rules")
    t = time.monotonic()
    with tracing.stage("retrieve") as sp:
        a.retrieval = r = retrieve(question)
        checks = check_retrieval(r)
        tracing.set_attrs(sp, tables=r.tables, prompt__modules=r.rules, definitions=r.definitions,
                          unsure=r.unsure)
        tracing.record_checks(sp, "retriever", checks)
    failed = [f"{x.name}: {x.message}" for x in checks if not x.passed]
    _timed(a, "retrieve", t, f"tables {r.tables}" + (f", unsure {r.unsure}" if r.unsure else "")
           + (f", checks failed {failed}" if failed else ""))

    if saved_point == "plan":         # classify and retrieve reran (rules, free); the plan didn't
        a.plan, a.resumed_from = plan_from_dict(checkpoint["data"]["plan"]), "plan"
        say("resume", "resuming from the saved plan")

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
            say("plan", "planning again: the Reviewer sent the plan back" if rejected is not None else "planning")
            with tracing.stage("plan", sent_back=rejected is not None, feedback=feedback) as sp:
                a.plan = p = make_plan(question, retrieval=r, model=model, profile=profile, run_id=run_id,
                                       feedback=feedback, rejected=rejected)
                tracing.set_attrs(sp, source=p.source, metric=p.metric, answer=p.answer,
                                  filters=p.filters, group=p.group, top_n=p.top_n,
                                  definitions=p.definitions, unsure=p.unsure, refusal=p.refusal,
                                  failed=p.failed, problems=p.problems, steps=len(p.steps),
                                  adapter_changes=[str(x) for x in p.changes])
            feedback = None
            who = ("model (sent back)" if rejected is not None else
                   "rules" if p.source == "rules" else f"model (rules unsure: {', '.join(p.unsure)})")
            if p.refusal:
                a.status, a.reason = "cant_answer", f"The data has no {p.refusal}."
                _timed(a, "plan", t, f"{who}: refused, missing {p.refusal}")
                return
            if p.failed:
                a.status, a.reason = "failed", f"no valid plan: {p.failed}"
                _timed(a, "plan", t, f"{who}: failed: {p.failed}")
                return
            _timed(a, "plan", t, f"{who}: answer {p.answer}, {len(p.steps)} steps")
            keep("plan", {"plan": plan_to_dict(p)})

        t = time.monotonic()
        p = a.plan
        if a.analysis is not None:
            a.replaced.append(a.analysis)
        task = AnalystTask(question=question, steps=p.steps, tables=p.tables or r.tables,
                           output=p.output, rules=r.rules, definitions=p.definitions,
                           feedback=analysis_feedback)
        say("analyze", "writing the code again: the Reviewer sent it back" if analysis_feedback
            else "writing the code")
        with tracing.stage("analyze", sent_back=analysis_feedback is not None,
                           feedback=analysis_feedback, prompt__modules=r.rules) as sp:
            a.analysis = out = run_analyst(task, model=model, run_code=run_code, profile=profile, run_id=run_id)
            tracing.set_attrs(sp, status=out.status, attempts=len(out.attempts), fixes=out.fixes,
                              reason=out.reason)
            for at in out.attempts:
                tracing.record_checks(sp, f"analyst.attempt{at.number}", at.checks)
        _timed(a, "analyze", t, f"{out.status}, {len(out.attempts)} calls, {out.fixes} fixes"
               + (" (sent back)" if analysis_feedback else ""))
        analysis_feedback = None
        if out.status != "ok":
            a.status, a.reason = "failed", out.reason
            return

        say("review", "reviewing the answer")
        t = time.monotonic()
        with tracing.stage("review") as sp:
            v = review(Review(question, p, out.code or "", out.result), model=model,
                       profile=profile, run_id=run_id)
            tracing.set_attrs(sp, verdict=v.verdict, cause=v.cause, reason=v.reason, by=v.source,
                              notes=v.notes, problems=v.problems)
            tracing.record_checks(sp, "reviewer", v.checks)
        a.reviews.append(v)
        _timed(a, "review", t, f"{v.source}: {v.verdict}" + (f" ({v.cause}): {v.reason}" if v.cause else ""))
        if v.verdict == "approve":
            keep("approved", {"plan": plan_to_dict(p), "code": out.code or "", "result": out.result,
                              "notes": a.notes})
            _write_and_save(a, model, profile, save, say, out.code or "", out.result, a.notes)
            return
        if v.verdict == "failed":
            a.status, a.reason = "failed", f"the Reviewer gave no valid verdict: {v.reason}"
            return
        if a.send_backs == MAX_SEND_BACKS:
            a.status, a.reason = "failed", (f"still rejected after {MAX_SEND_BACKS} send-backs "
                                            f"({v.cause}): {v.reason}")
            return
        a.send_backs += 1
        say("review", f"sent back to the {'Planner' if v.cause == 'plan' else 'Analyst'} "
            f"({a.send_backs} of {MAX_SEND_BACKS}): {v.reason}")
        if v.cause == "plan":
            feedback = v.reason
        else:
            analysis_feedback = v.reason

def main() -> None:
    """Ask one question from the terminal and watch it run:

        uv run python -m agents.pipeline "What was total revenue in the UK in 2011?"
    """
    import argparse
    ap = argparse.ArgumentParser(description="Answer one question, with live status updates.")
    ap.add_argument("question")
    ap.add_argument("--profile", default=None)
    ap.add_argument("--no-save", action="store_true", help="don't store the report")
    ap.add_argument("--trace", action="store_true",
                    help=f"send the trace to Jaeger ({tracing.DEFAULT_ENDPOINT})")
    args = ap.parse_args()
    tracing_on = tracing.setup(tracing.DEFAULT_ENDPOINT if args.trace else None)
    a = answer(args.question, profile=args.profile, save=None if args.no_save else store.save_report,
               on_status=lambda u: print(f"[{u.seconds:6.1f} s] {u.stage:11} {u.message}", flush=True))
    print(f"\n{a.status.upper()}: " + (a.report.sentence if a.report else a.reason or ""))
    print(f"used: {a.used}")
    if tracing_on:
        tracing.flush()
        print(f"trace: {tracing.trace_url(a.trace_id)}")


if __name__ == "__main__":
    main()
