"""Build the Analyst's messages (step 2.2).

Two kinds of call, and both are rebuilt from scratch every time:

  first call   system prompt + the task (question, plan, expected result)
  fix call     the same system prompt + the task + ONLY the latest code and
               its problem + a one-line summary of each earlier problem

That is the context budget: the fix prompt has the same size on the 3rd
attempt as on the 1st, instead of growing with every attempt (resending the
whole conversation makes total tokens grow with the square of the calls).
Sandbox output is trimmed before it goes into a prompt; the full output is
kept in the AnalystResult for the Reviewer and Writer.

The system prompt is identical on every call, which also lets providers
that cache prompt prefixes reuse it. It is assembled by the rules layer's
prompt builder (rules/prompts.py): base prompt from prompts/analyst.md, then
the plan's tables, data rules and definitions from data/dictionary.yaml.
"""

import json
import math
from dataclasses import dataclass, field

from data import dictionary
from rules import prompts

TRACEBACK_LINES = 10   # last ~10 lines of a traceback are where the cause is
RESULT_ROWS = 20       # shape + first 20 rows of a DataFrame result
STDOUT_CHARS = 1500
REPLY_CHARS = 1500
MAX_VALUES_SHOWN = 12   # a column's allowed values go in the prompt only if this few


@dataclass
class AnalystTask:
    """What the Analyst gets: in Phase 2 from the Planner + Retriever, for now by hand."""
    question: str
    steps: list[str]
    tables: list[str]
    output: str = ""                                       # what `result` should look like
    rules: list[str] = field(default_factory=list)         # data rules: rules.prompts.modules_for_question()
    definitions: list[str] = field(default_factory=list)   # names from dictionary.yaml definitions
    feedback: str | None = None   # Reviewer's reason when the analysis was sent back (step 2.6)


@dataclass
class Problem:
    """Why an attempt failed, in the words the Analyst will see."""
    kind: str        # bug | too_heavy | format | sandbox
    summary: str     # one line, for the "earlier attempts" list
    details: str     # trimmed details for the next fix call


INSTRUCTIONS = {
    "bug": "Fix the code. Keep what worked and change what caused the problem.",
    "too_heavy": (
        "The code was too slow or used too much memory. Do not just patch it: use a "
        "lighter approach. Select only the needed columns right after load_table, "
        "aggregate (groupby) before joining or sorting, and avoid loops over rows and "
        "apply() with Python functions."),
    "format": "Reply with exactly one ```python code block containing the whole code.",
}


def _column_line(name: str, col: dict) -> str:
    extra = ", may be missing" if col.get("nullable") else ""
    # short lists only (invoice_type, product_type): the 43 countries would add
    # ~150 tokens to every call, and the planner already spells countries (2.5)
    shown = col.get("values") and len(col["values"]) <= MAX_VALUES_SHOWN
    values = f" Values: {col['values']}." if shown else ""
    return f"  - {name} ({col['type']}{extra}): {col['description']}{values}"


def data_section(tables: list[str]) -> str:
    d = dictionary.load()
    lines = ["Data:", d["dataset"]["coverage"]["note"].strip(), ""]
    for name in tables:
        t = d["tables"].get(name)
        if t is None:
            raise ValueError(f"unknown table {name!r}; it is not in data/dictionary.yaml")
        lines.append(f"Table {name}: {t['grain']}.")
        if t.get("description"):
            lines.append(" ".join(t["description"].split()))
        lines.extend(_column_line(c, info) for c, info in t["columns"].items())
        lines.append("")
    return "\n".join(lines).rstrip()


def definitions_section(names: list[str]) -> str:
    known = dictionary.definitions()
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ValueError(f"unknown definitions {unknown}; see 'definitions' in data/dictionary.yaml")
    lines = []
    for n in names:
        note = f" ({' '.join(known[n]['note'].split())})" if known[n].get("note") else ""
        lines.append(f"- {n} = {known[n]['formula']}{note}")
    return "Definitions to use:\n" + "\n".join(lines) if lines else ""


def system_prompt(task: AnalystTask) -> str:
    """Base prompt (prompts/analyst.md) + the plan's tables + data rules + definitions."""
    return prompts.assemble(prompts.base("analyst"), data_section(task.tables),
                            prompts.rules_text(task.rules), definitions_section(task.definitions))


def task_text(task: AnalystTask) -> str:
    lines = [f"Question: {task.question}"]
    if task.steps:   # no steps = the Analyst plans itself (the no-plan test, 2.5)
        lines += ["", "Plan:"] + [f"{i}. {s}" for i, s in enumerate(task.steps, 1)]
    if task.output:
        lines += ["", f"Set `result` to: {task.output}"]
    if task.feedback:
        lines += ["", prompts.module("retry", reason=task.feedback)]
    return "\n".join(lines)


def first_messages(task: AnalystTask) -> list[dict]:
    return [{"role": "system", "content": system_prompt(task)},
            {"role": "user", "content": task_text(task)}]


def fix_messages(task: AnalystTask, attempt: int, code: str | None, reply: str,
                 problem: Problem, earlier: list[Problem]) -> list[dict]:
    """The next call after attempt `attempt` failed with `problem`."""
    if code is not None:
        shown = f"Your code from attempt {attempt}:\n```python\n{code.strip()}\n```"
    else:
        shown = f"Your reply from attempt {attempt} (end of it):\n{trim_tail(reply, REPLY_CHARS)}"
    lines = [task_text(task), "", shown, "",
             f"Problem ({problem.kind}): {problem.summary}"]
    if problem.details:
        lines += [problem.details]
    if earlier:
        lines += ["", "Earlier attempts failed with:"]
        lines += [f"- attempt {i}: {p.summary}" for i, p in enumerate(earlier, 1)]
    lines += ["", f"What to do: {INSTRUCTIONS.get(problem.kind, INSTRUCTIONS['bug'])}"]
    return [{"role": "system", "content": system_prompt(task)},
            {"role": "user", "content": "\n".join(lines)}]


# --- trimming ---------------------------------------------------------------

def trim_tail(text: str | None, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return f"[... {len(text) - limit} characters cut ...]\n{text[-limit:]}"


def trim_traceback(tb: str | None, lines: int = TRACEBACK_LINES) -> str:
    kept = (tb or "").rstrip().splitlines()
    if len(kept) <= lines:
        return "\n".join(kept)
    return "\n".join([f"[... {len(kept) - lines} lines cut ...]", *kept[-lines:]])


def _fmt(v) -> str:
    if isinstance(v, float):
        return "NaN" if math.isnan(v) else repr(v)
    return str(v)


def summarize_result(result: dict | None, rows: int = RESULT_ROWS) -> str:
    """A short text view of the sandbox's `result` (see harness.describe)."""
    if result is None:
        return "result: (not set)"
    kind = result.get("type")
    if kind == "scalar":
        return f"result: {_fmt(result['value'])}"
    if kind == "dataframe":
        r, c = result["shape"]
        head = [" | ".join(result["columns"])]
        head += [" | ".join(_fmt(v) for v in row) for row in result["rows"][:rows]]
        more = f"\n[... {r - rows} more rows]" if r > rows else ""
        return f"result: DataFrame, {r} rows x {c} columns\n" + "\n".join(head) + more
    if kind == "json":
        return "result: " + trim_tail(json.dumps(result["value"], default=str), 2000)
    return "result: " + trim_tail(result.get("repr", ""), 2000)


def estimate_tokens(messages: list[dict]) -> int:
    """Rough size before sending (~4 characters a token); the provider reports the real count."""
    return sum(len(m.get("content") or "") for m in messages) // 4
