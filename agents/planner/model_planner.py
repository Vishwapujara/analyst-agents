"""The model Planner (step 2.5, ADR-12): plans what the rules could not.

    p = make_plan("How many customers have placed only one order?")
    p.source       'model'           (the rules were unsure: a condition)
    p.steps        [...]
    p.refusal      None              or "cost of goods": data we don't have

make_plan() tries the rule-based planner first; only an unsure rule plan goes
to the model, so most questions cost no planning tokens.

What the model gets (rebuilt for each call, like the Analyst's prompt):
  - prompts/planner.md: role, how to plan, the JSON fields
  - the Retriever's tables in full, and the other tables in one line each
    (it may name them: the after-check confirms they exist)
  - the data rules for the question's tags, every approved definition
  - two example plans WRITTEN BY THE RULE-BASED PLANNER, so model plans and
    rule plans have the same format and level of detail
  - the question, and why the rules were unsure

After-checks on its reply (the checks framework, 2.3): valid JSON, required
fields with the right types, only approved definitions, only real tables,
the answer named in the output. A failure gets ONE retry with the reason
(design.md retry table: a second format failure usually means a prompt bug).
"""

import json
import re
from typing import Callable

from agents.analyst.prompt import data_section
from agents.model_layer import ModelResponse, complete
from agents.planner.rules_planner import Plan
from agents.planner.rules_planner import plan as rules_plan
from agents.retriever import Retrieval, retrieve
from data import dictionary
from rules import prompts, switch
from rules.checks import Check, first_failure, run_checks

MAX_RETRIES = 1
JSON_BLOCK = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL)
SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")

WHY = {   # the rule planner's unsure reasons, said so the model can act on them
    "no_metric": "no approved metric's keywords are in the question",
    "condition": "it has a condition on each customer or product (e.g. 'only one order')",
    "relative_period": "it uses a relative date ('last year'); the data ends on 2011-12-09, "
                       "so say which period you assume, or refuse if it can't be known",
    "several_periods": "it mentions more than one period",
    "needs_two_years": "a retention question needs two years to compare",
    "group_not_supported": "it asks for a ratio per group",
    "period_outside_data": "its period is outside the data",
    "sent_back": "a reviewer rejected the earlier plan (below)",
    "rules_off": "the rule planner is switched off for this run: plan the question yourself",
}

EXAMPLE_QUESTIONS = ["What was total revenue in Germany in 2010?",
                     "Which 3 products sold the most units?"]

FIELDS = {"answerable": bool, "missing_data": (str, type(None)), "definitions": list,
          "tables": list, "steps": list, "answer": (str, type(None)),
          "group_columns": list, "top_n": (int, type(None)), "output": (str, type(None))}


def plan_json(p: Plan) -> dict:
    """A plan in the JSON the model writes (also used for the examples)."""
    return {"answerable": p.refusal is None, "missing_data": p.refusal,
            "definitions": p.definitions, "tables": p.tables, "steps": p.steps,
            "answer": p.answer, "group_columns": p.group_columns, "top_n": p.top_n,
            "output": p.output}


def _examples() -> str:
    parts = []
    for q in EXAMPLE_QUESTIONS:
        p = rules_plan(q)
        parts.append(f"Question: {q}\n```json\n{json.dumps(plan_json(p), indent=1)}\n```")
    return "Examples of good plans:\n\n" + "\n\n".join(parts)


def _other_tables(chosen: list[str]) -> str:
    rest = [f"- {n}: {t['grain']}; use for {t.get('use_for', '')}"
            for n, t in dictionary.tables().items() if n not in chosen]
    return "Other tables (name them in \"tables\" if you need them):\n" + "\n".join(rest) if rest else ""


def _definitions() -> str:
    lines = [f"- {n} = {d['formula']}" for n, d in dictionary.definitions().items()]
    return "Approved definitions (use only these names):\n" + "\n".join(lines)


def system_prompt(r: Retrieval) -> str:
    tables = r.tables or list(dictionary.tables())
    return prompts.assemble(prompts.base("planner"), data_section(tables), _other_tables(tables),
                            prompts.rules_text(r.rules), _definitions(), _examples())


def user_prompt(question: str, unsure: list[str], feedback: str | None = None,
                rejected: Plan | None = None) -> str:
    if feedback:   # a send-back from the Reviewer (step 2.6)
        earlier = "\n".join(f"{i}. {s}" for i, s in enumerate(rejected.steps, 1)) if rejected else "(not shown)"
        return (f"Question: {question}\n\nThe earlier plan was:\n{earlier}\n\n"
                f"A reviewer rejected the earlier plan because: {feedback}\n"
                "Write a new plan that fixes this, or refuse if the question needs data we do not have.")
    why = "; ".join(WHY.get(u, u) for u in unsure)
    return f"Question: {question}\n\nThe rule-based planner could not plan it because: {why}."


# --- reading and checking the reply ---------------------------------------------------

def parse(text: str) -> dict | str:
    """The JSON object in the reply, or a problem the model can act on."""
    blocks = JSON_BLOCK.findall(text)
    raw = blocks[-1] if blocks else text[text.find("{"): text.rfind("}") + 1]
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as e:
        return f"the reply is not valid JSON ({e.msg} at line {e.lineno}); reply with one ```json block"
    return value if isinstance(value, dict) else "the reply must be one JSON object, not a list or a value"


def fields_present(d: dict) -> str | None:
    missing = [f for f in FIELDS if f not in d]
    if missing:
        return f"missing fields {missing}; every field is required (null where it doesn't apply)"
    if not isinstance(d["answerable"], bool):
        return "answerable must be true or false"
    if not d["answerable"]:
        return None   # a refusal: the other fields may be null; refusal_named checks it
    wrong = [f"{f} must be {t.__name__ if isinstance(t, type) else ' or '.join(x.__name__ for x in t)}"
             for f, t in FIELDS.items() if not isinstance(d[f], t)]
    if not isinstance(d["output"], str):
        wrong.append("output must be a string saying what `result` is")
    return "; ".join(dict.fromkeys(wrong)) or None


def refusal_named(d: dict) -> str | None:
    """A refusal must say WHICH data is missing: a refusal that names nothing
    is usually a question the model didn't understand, not one we can't answer.
    (2.5: the first run refused "the stuff people sent back" with nothing named,
    and the type check's message, "output must be str", hid that.)"""
    missing = d["missing_data"]
    if d["answerable"] is False and isinstance(missing, list):   # 2.5: gpt-oss sent a list
        return 'missing_data must be one string, e.g. "warehouse data", not a list'
    if d["answerable"] is False and not (isinstance(missing, str) and missing.strip()):
        return ("answerable is false but missing_data is empty. If the tables CAN answer it "
                "(returns, revenue, customers, products, orders), plan it; refuse only when you "
                "can name data that is not in the tables")
    return None


def definitions_approved(d: dict) -> str | None:
    if not d["answerable"]:
        return None
    known = dictionary.definitions()
    bad = [n for n in d["definitions"] if n not in known]
    return f"not approved definitions: {bad}; use only: {', '.join(known)}" if bad else None


def tables_exist(d: dict) -> str | None:
    if not d["answerable"]:
        return None
    known = dictionary.tables()
    bad = [t for t in d["tables"] if t not in known]
    if bad:
        return f"tables that don't exist: {bad}; tables: {', '.join(known)}"
    return None if d["tables"] else "name the tables the steps use"


def steps_and_answer(d: dict) -> str | None:
    if not d["answerable"]:
        return None
    if not d["steps"] or not all(isinstance(s, str) and s.strip() for s in d["steps"]):
        return "steps must be a non-empty list of strings"
    if not (d["answer"] and SNAKE.match(d["answer"])):
        return "answer must name the result's key or column in snake_case, e.g. net_revenue"
    if d["answer"] not in (d["output"] or ""):
        return f"output must mention the answer {d['answer']!r}"
    return None


CHECKS = [   # all essential: without them the plan can't be used at all
    Check("fields_present", fields_present, essential=True),
    Check("refusal_named", refusal_named, essential=True),
    Check("definitions_approved", definitions_approved, essential=True),
    Check("tables_exist", tables_exist, essential=True),
    Check("steps_and_answer", steps_and_answer, essential=True),
]


def check(d: dict) -> str | None:
    """The first problem with a parsed plan (checks stop at the first: later
    checks assume the fields exist)."""
    for c in CHECKS:
        failed = first_failure(run_checks([c], d))
        if failed:
            return failed.message
    return None


# --- the agent ----------------------------------------------------------------------------

def model_plan(question: str, unsure: list[str], r: Retrieval, *,
               model: Callable[..., ModelResponse] = complete, profile: str | None = None,
               run_id: str | None = None, feedback: str | None = None,
               rejected: Plan | None = None) -> Plan:
    p = Plan(question, source="model", unsure=list(unsure))
    messages = [{"role": "system", "content": system_prompt(r)},
                {"role": "user", "content": user_prompt(question, unsure, feedback, rejected)}]
    for attempt in range(MAX_RETRIES + 1):
        response = model("planner", messages, profile=profile, run_id=run_id,
                         step=f"plan-{attempt + 1}")
        p.calls += 1
        p.input_tokens += response.input_tokens
        p.output_tokens += response.output_tokens
        d = parse(response.text)
        problem = d if isinstance(d, str) else check(d)
        if problem is None:
            if not d["answerable"]:
                p.refusal = d["missing_data"].strip()
                return p
            p.definitions, p.tables, p.steps = d["definitions"], d["tables"], d["steps"]
            p.answer, p.group_columns, p.top_n, p.output = (d["answer"], d["group_columns"],
                                                            d["top_n"], d["output"])
            return p
        p.problems.append(problem)
        # the retry: the same prompt, the reply, and what was wrong with it
        messages = messages[:2] + [{"role": "assistant", "content": response.text},
                                   {"role": "user", "content": prompts.module("retry", reason=problem)
                                    + "\nReply again with the whole plan as one ```json block."}]
    p.failed = p.problems[-1]
    return p


def make_plan(question: str, *, retrieval: Retrieval | None = None,
              model: Callable[..., ModelResponse] = complete, profile: str | None = None,
              run_id: str | None = None, feedback: str | None = None,
              rejected: Plan | None = None) -> Plan:
    """Rules first; the model only when the rules are unsure (ADR-12), or
    for every question when the rules layer is off (RULES=off, 2.10).

    A plan sent back by the Reviewer (`feedback`, 2.6) always goes to the
    model: the rules would only write the same plan again."""
    if feedback:
        return model_plan(question, ["sent_back"], retrieval or retrieve(question), model=model,
                          profile=profile, run_id=run_id, feedback=feedback, rejected=rejected)
    if not switch.enabled():   # rules off (2.10): the semantic layer is a rule too
        return model_plan(question, ["rules_off"], retrieval or retrieve(question),
                          model=model, profile=profile, run_id=run_id)
    p = rules_plan(question)
    if not p.unsure:
        return p
    return model_plan(question, p.unsure, retrieval or retrieve(question),
                      model=model, profile=profile, run_id=run_id)
