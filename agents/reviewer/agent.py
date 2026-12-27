"""The Reviewer (step 2.6): rules first, then a model reads question, plan, code
and result together.

    v = review(Review(question, plan, code, result))
    v.verdict   'approve' | 'reject' | 'failed' (no valid verdict after the retry)
    v.cause     'analysis' | 'plan'    who must fix it (the send-back goes there)
    v.reason    what is wrong, where, what to do
    v.source    'rules' | 'model'      who decided
    v.notes     things the report must mention that don't change the answer
                (e.g. excluded rows the code didn't count): go to the Writer,
                never a send-back (2.6: g_q16 was rejected for this)

Rules first (agents/reviewer/checks.py): a failed rule is a certain problem in
the result, so it rejects at once (cause: analysis) with no model call. Only
results the rules can't fault go to the model, with the rules that passed, so
it doesn't spend its attention re-checking them.

What the model gets: prompts/reviewer.md, the columns of the tables the code
reads, the question's data rules, the approved definitions; then the question,
the plan, the code and a summary of the result. Never the raw data.

After-checks on its reply, as for the Planner: valid JSON, a verdict, a cause
and a specific reason for a reject. One retry with the reason.
"""

import re
from dataclasses import dataclass, field
from typing import Callable

from agents.analyst.prompt import data_section, summarize_result
from agents.model_layer import ModelResponse, complete
from agents.planner.model_planner import parse
from agents.reviewer.checks import Review, review_rules
from data import dictionary
from rules import prompts
from rules.checks import Check, CheckResult, first_failure, run_checks

MAX_RETRIES = 1
LOADS = re.compile(r"load_table\(\s*['\"](\w+)['\"]")
MIN_REASON = 20            # characters: "wrong" is not a reason the Analyst can act on


@dataclass
class Verdict:
    verdict: str                        # approve | reject | failed
    cause: str | None = None            # analysis | plan
    reason: str | None = None
    source: str = "rules"               # rules | model
    notes: list[str] = field(default_factory=list)            # for the report, not a reject
    checks: list[CheckResult] = field(default_factory=list)   # the Reviewer's rules, for the trace
    problems: list[str] = field(default_factory=list)         # what the after-checks sent back
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


# --- the prompt ---------------------------------------------------------------------

def tables_used(r: Review) -> list[str]:
    known = dictionary.tables()
    found = [t for t in dict.fromkeys(LOADS.findall(r.code)) if t in known]
    return found or [t for t in r.plan.tables if t in known] or ["sales_lines"]


def _definitions() -> str:
    lines = [f"- {n} = {d['formula']}" for n, d in dictionary.definitions().items()]
    return "Approved definitions:\n" + "\n".join(lines)


def system_prompt(r: Review) -> str:
    return prompts.assemble(prompts.base("reviewer"), data_section(tables_used(r)),
                            prompts.rules_text(prompts.modules_for_question(r.question)),
                            _definitions())


def user_prompt(r: Review, passed: list[str]) -> str:
    p = r.plan
    who = "the rule-based planner" if p.source == "rules" else "the model planner"
    plan = [f"Plan (from {who}):"] + [f"{i}. {s}" for i, s in enumerate(p.steps, 1)]
    if p.answer:
        plan.append(f"Answer: {p.answer}")
    if p.output:
        plan.append(f"Output: {p.output}")
    if p.filters:
        plan.append("Filters: " + ", ".join(f"{k} {v}" for k, v in p.filters.items()))
    if p.assumptions:
        plan.append("Assumptions: " + "; ".join(p.assumptions))
    return "\n\n".join([
        f"Question: {r.question}",
        "\n".join(plan),
        f"Code:\n```python\n{r.code.strip()}\n```",
        summarize_result(r.result),
        "Automatic checks that passed: " + (", ".join(passed) or "none"),
    ])


# --- checking the reply ------------------------------------------------------------

def verdict_valid(d: dict) -> str | None:
    if d.get("verdict") not in ("approve", "reject"):
        return 'verdict must be "approve" or "reject"'
    return None


def reject_explained(d: dict) -> str | None:
    if d["verdict"] != "reject":
        return None
    if d.get("cause") not in ("analysis", "plan"):
        return 'a reject needs cause "analysis" (the code is wrong) or "plan" (the plan is wrong)'
    reason = d.get("reason")
    if not (isinstance(reason, str) and len(reason.strip()) >= MIN_REASON):
        return "a reject needs a specific reason: what is wrong, where, and what to do instead"
    return None


def notes_listed(d: dict) -> str | None:
    notes = d.get("notes", [])
    if notes is None or (isinstance(notes, list) and all(isinstance(n, str) for n in notes)):
        return None
    return "notes must be a list of strings (an empty list if there are none)"


CHECKS = [Check("verdict_valid", verdict_valid, essential=True),
          Check("reject_explained", reject_explained, essential=True),
          Check("notes_listed", notes_listed, essential=True)]


def check(d: dict) -> str | None:
    for c in CHECKS:
        failed = first_failure(run_checks([c], d))
        if failed:
            return failed.message
    return None


# --- the agent -----------------------------------------------------------------------

def review(r: Review, *, model: Callable[..., ModelResponse] = complete,
           profile: str | None = None, run_id: str | None = None,
           rules_on: bool | None = None) -> Verdict:
    checks = review_rules(r, rules_on=rules_on)
    failed = first_failure(checks)
    if failed:
        return Verdict("reject", "analysis", f"{failed.name}: {failed.message}", "rules", checks=checks)

    v = Verdict("failed", source="model", checks=checks)
    messages = [{"role": "system", "content": system_prompt(r)},
                {"role": "user", "content": user_prompt(r, [c.name for c in checks])}]
    for attempt in range(MAX_RETRIES + 1):
        response = model("reviewer", messages, profile=profile, run_id=run_id,
                         step=f"review-{attempt + 1}")
        v.calls += 1
        v.input_tokens += response.input_tokens
        v.output_tokens += response.output_tokens
        d = parse(response.text)
        problem = d if isinstance(d, str) else check(d)
        if problem is None:
            v.verdict = d["verdict"]
            v.notes = [n.strip() for n in d.get("notes") or [] if n.strip()]
            if v.verdict == "reject":
                v.cause, v.reason = d["cause"], d["reason"].strip()
            return v
        v.problems.append(problem)
        messages = messages[:2] + [{"role": "assistant", "content": response.text},
                                   {"role": "user", "content": f"Your reply was not usable: {problem}. "
                                    "Reply again with one ```json block."}]
    v.reason = f"no valid verdict: {v.problems[-1]}"
    return v
