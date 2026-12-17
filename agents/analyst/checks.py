"""After-checks on the Analyst's run (step 2.2): turn a sandbox result into a
Problem the Analyst can fix, or None when the result is usable.

Code that ran without an error can still be wrong in an obvious way:
  - no result, or an empty one (0 rows, None, NaN, or every number 0):
    usually a filter that matched nothing, e.g. country == 'UK' when the
    data says 'United Kingdom'
  - a negative total for revenue, sales, returns, counts
  - a percentage outside 0-100

These checks are deliberately simple and only catch impossible results.
Whether a plausible result answers the question is the Reviewer's job (2.6).
Checks look at the names in the result, which is why the prompt asks for
named numbers and _pct names.
"""

import math

from agents.analyst.prompt import (STDOUT_CHARS, Problem, summarize_result,
                                   trim_tail, trim_traceback)
from mcp_servers.sandbox.runner import SandboxResult

# Words in a name that mean "this can't be negative in total".
NON_NEGATIVE = ("revenue", "sales", "returns", "spend", "spent", "order", "customer",
                "count", "units", "quantity", "aov")
PERCENT = ("pct", "percent", "share", "rate")
# The sum of nothing is 0, so a filter that matched no rows shows up as a 0,
# not as an empty result (e.g. country == 'UK'). A real answer of exactly 0
# is rare in this data; if one comes up, the Reviewer will need to allow it.
ZERO = ("the result is 0, which usually means a filter matched no rows: "
        "check the filter values against the data (e.g. country names)")


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _is_missing(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


def _name_kind(name: str) -> str | None:
    n = str(name).lower()
    if any(w in n for w in PERCENT) or "%" in n:
        return "percent"
    if any(w in n for w in NON_NEGATIVE):
        return "non_negative"
    return None


def _check_value(name: str, v) -> str | None:
    if not _is_number(v) or _is_missing(v):
        return None
    kind = _name_kind(name)
    if kind == "percent" and not 0 <= v <= 100:
        return f"{name} = {v} is not a percentage from 0 to 100"
    if kind == "non_negative" and v < 0:
        return f"{name} = {v} is negative, which is impossible for a total"
    return None


def _check_dataframe(result: dict) -> str | None:
    if result["shape"][0] == 0:
        return "the result is empty (0 rows): check the filters against the real values in the data"
    rows = result["rows"]  # the first 1000 rows (enough for a sanity check)
    for i, col in enumerate(result["columns"]):
        values = [r[i] for r in rows if _is_number(r[i]) and not _is_missing(r[i])]
        if not values:
            if rows and all(_is_missing(r[i]) for r in rows):
                return f"column {col} is empty (all values missing)"
            continue
        kind = _name_kind(col)
        if kind == "percent" and any(not 0 <= v <= 100 for v in values):
            bad = next(v for v in values if not 0 <= v <= 100)
            return f"column {col} has {bad}, not a percentage from 0 to 100"
        # Single rows can be negative (e.g. net revenue of a product returned
        # more than sold within the data); the column's total cannot.
        if kind == "non_negative" and sum(values) < 0:
            return f"column {col} adds up to {sum(values)}, a negative total"
    return None


def check_result(result: dict | None) -> str | None:
    """Return what is wrong with `result`, or None."""
    if result is None:
        return "the code did not set the variable `result`"
    kind = result.get("type")
    if kind == "scalar":
        v = result["value"]
        if _is_missing(v):
            return "the result is empty (None or NaN): check the filters"
        if _is_number(v) and v == 0:
            return ZERO
        return None
    if kind == "dataframe":
        return _check_dataframe(result)
    if kind == "json":
        v = result["value"]
        if v in ({}, [], None):
            return "the result is empty"
        if isinstance(v, dict):
            missing = [k for k, x in v.items() if _is_missing(x)]
            if missing:
                return f"the result has empty values for {missing}: check the filters"
            numbers = [x for x in v.values() if _is_number(x)]
            if numbers and all(x == 0 for x in numbers):
                return ZERO
            for k, x in v.items():
                problem = _check_value(k, x)
                if problem:
                    return problem
        return None
    return "`result` must be a number, a dict of named numbers, or a DataFrame"


def problem_from_run(run: SandboxResult) -> Problem | None:
    """What the Analyst is told about a run; None when it ran fine and passed the checks."""
    stdout = f"Printed output (end):\n{trim_tail(run.stdout, STDOUT_CHARS)}" if run.stdout.strip() else ""

    if run.status == "ok":
        problem = check_result(run.result)
        if problem is None:
            return None
        details = "\n".join(p for p in [summarize_result(run.result), stdout] if p)
        return Problem("bug", f"ran, but {problem}", details)

    if run.kind == "too_heavy":
        return Problem("too_heavy", f"{run.status}: {run.message}",
                       f"Peak memory {run.peak_memory_mb:.0f} MB, ran {run.duration_ms / 1000:.1f} s.")

    if run.kind == "sandbox":
        return Problem("sandbox", f"the sandbox failed: {run.message}", trim_traceback(run.traceback))

    where = f" at line {run.line}: {run.source_line}" if run.line else ""
    summary = f"{run.error_type}{where}: {run.message}".strip()
    details = "\n".join(p for p in [trim_traceback(run.traceback), stdout] if p)
    return Problem("bug", " ".join(summary.split())[:300], details)
