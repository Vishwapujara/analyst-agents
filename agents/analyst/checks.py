"""The Analyst's own checks (step 2.2, moved into the checks framework in 2.3).

Before running the code:
  columns_exist         every column it reads is in a loaded table or created
                        by the code (catches invented names like 'Price')
  whole_days            a datetime compared with `<= '2011-12-09'` (a date with
                        no time) stops at midnight and drops the rest of that
                        day (2.6: the Reviewer model missed it in q11 and q22)
After running it (code that ran can still be obviously wrong):
  result_is_set         essential: the code set `result`
  result_type           essential: a number, a dict of named numbers, or a DataFrame
  values_are_plain      a dict value that is a pandas Series/DataFrame turned into
                        text (2.5, from q25 without a plan)
  values_are_finite     inf anywhere: a division by zero (2.5, q12 end to end)
  not_empty             0 rows, None, NaN, all values missing
  not_all_zero          the sum of nothing is 0: a filter that matched no rows
                        (country == 'UK') shows up as 0, not as "empty"
  money_not_missing     a sales/revenue column with SOME missing values: tables
                        combined without filling the gaps (2.3, from q16)
  values_vary           3+ rows where EVERY money column is the same: a total
                        copied onto every row (2.3, from q04 with rules off)
  totals_not_negative   revenue, sales, returns, counts can't be negative in total
  percentages_in_range  names with pct/percent/share/rate must be 0-100

These only catch impossible results. Whether a plausible result answers the
question is the Reviewer's job (2.6). They look at the names in the result,
which is why the prompt asks for named numbers and _pct names.
"""

import math
import re
from datetime import date, timedelta

from agents.analyst.prompt import (STDOUT_CHARS, Problem, summarize_result,
                                   trim_tail, trim_traceback)
from mcp_servers.sandbox.runner import SandboxResult
from rules import columns
from rules.checks import Check, CheckResult, first_failure, run_checks

# Words in a name that mean "this can't be negative in total".
NON_NEGATIVE = ("revenue", "sales", "returns", "spend", "spent", "order", "customer",
                "count", "units", "quantity", "aov")
PERCENT = ("pct", "percent", "share", "rate")
# A real answer of exactly 0 is rare in this data; if one comes up, the
# Reviewer will need to allow it.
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


def _named_values(result: dict) -> list[tuple[str, float]]:
    """(name, number) pairs from a dict result."""
    if result.get("type") == "json" and isinstance(result["value"], dict):
        return [(k, v) for k, v in result["value"].items() if _is_number(v) and not _is_missing(v)]
    return []


def _numeric_columns(result: dict) -> list[tuple[str, list[float]]]:
    """(column, numbers) from a DataFrame result (its first 1000 rows)."""
    if result.get("type") != "dataframe":
        return []
    out = []
    for i, col in enumerate(result["columns"]):
        values = [r[i] for r in result["rows"] if _is_number(r[i]) and not _is_missing(r[i])]
        if values:
            out.append((col, values))
    return out


# --- before running ------------------------------------------------------------

def columns_exist(code: str) -> str | None:
    unknown = columns.unknown_columns(code)
    return columns.explain(unknown, code) if unknown else None


# A date with no time on the right of <= or in between(): on a datetime column
# that means "until 00:00 that day". Comparisons on .dt.date are fine.
UPTO_DATE = re.compile(r"(?<![<>=!])<=\s*['\"](\d{4}-\d{2}-\d{2})['\"]")
BETWEEN = re.compile(r"\.between\(\s*['\"]\d{4}-\d{2}-\d{2}['\"]\s*,\s*['\"](\d{4}-\d{2}-\d{2})['\"]")


def whole_days(code: str) -> str | None:
    for line in code.splitlines():
        if ".dt.date" in line or ".dt.normalize()" in line:
            continue
        m = UPTO_DATE.search(line) or BETWEEN.search(line)
        if m:
            day = m.group(1)
            after = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
            return (f"`{line.strip()[:80]}` compares a datetime with {day!r}, which means "
                    f"{day} 00:00: the rest of that day is dropped (dates have times). "
                    f"Use `< '{after}'`, the day after")
    return None


# --- after running (the value is the sandbox's `result`) ------------------------

def result_is_set(result: dict | None) -> str | None:
    return "the code did not set the variable `result`" if result is None else None


def result_type(result: dict | None) -> str | None:
    if result is not None and result.get("type") not in ("scalar", "json", "dataframe"):
        return "`result` must be a number, a dict of named numbers, or a DataFrame"
    return None


def values_are_plain(result: dict | None) -> str | None:
    """A pandas Series or DataFrame put inside a dict reaches us as its printed
    text ("0    3.64\ndtype: float64"): the code meant a number (2.5, from q25)."""
    if result is None or result.get("type") != "json" or not isinstance(result["value"], dict):
        return None
    bad = [k for k, v in result["value"].items()
           if isinstance(v, str) and ("\n" in v or "dtype:" in v)]
    if bad:
        return (f"the value of {bad[0]!r} is a pandas Series or DataFrame, not a number: "
                f"take the single value with .item() or float(), e.g. float(s.iloc[0])")
    return None


def values_are_finite(result: dict | None) -> str | None:
    """inf is never an answer: it means a division by zero (2.5, q12 returned an
    average order value of inf). JSON turns it into Infinity, which arrives as
    float('inf'). In a DataFrame pandas writes inf as null, so the sandbox
    sets "infinite": true instead."""
    if result is None:
        return None
    kind = result.get("type")
    values = ([result["value"]] if kind == "scalar" else
              list(result["value"].values()) if kind == "json" and isinstance(result["value"], dict) else
              [v for row in result["rows"] for v in row] if kind == "dataframe" else [])
    if result.get("infinite") or any(isinstance(v, float) and math.isinf(v) for v in values):
        return ("the result contains inf: a division by zero. Check the denominator "
                "(e.g. a count that is 0, or two tables whose rows don't line up)")
    return None


def not_empty(result: dict | None) -> str | None:
    if result is None:
        return None
    kind = result.get("type")
    if kind == "scalar" and _is_missing(result["value"]):
        return "the result is empty (None or NaN): check the filters"
    if kind == "json":
        v = result["value"]
        if v in ({}, [], None):
            return "the result is empty"
        if isinstance(v, dict):
            missing = [k for k, x in v.items() if _is_missing(x)]
            if missing:
                return f"the result has empty values for {missing}: check the filters"
    if kind == "dataframe":
        if result["shape"][0] == 0:
            return "the result is empty (0 rows): check the filters against the real values in the data"
        rows = result["rows"]
        for i, col in enumerate(result["columns"]):
            if rows and all(_is_missing(r[i]) for r in rows):
                return f"column {col} is empty (all values missing)"
    return None


MONEY = ("revenue", "sales", "returns", "spend", "spent", "value", "aov")


def money_not_missing(result: dict | None) -> str | None:
    """A money column with SOME missing values: usually two tables combined
    without filling the gaps, e.g. gross - returns for a customer with no
    returns gives NaN instead of the gross (seen in 2.2, q16)."""
    if result is None or result.get("type") != "dataframe":
        return None
    rows = result["rows"]
    for i, col in enumerate(result["columns"]):
        name = str(col).lower()
        # A blank returns value just means "no returns"; a blank revenue or
        # sales value means the arithmetic went wrong.
        if "return" in name or not any(w in name for w in MONEY):
            continue
        missing = sum(_is_missing(r[i]) for r in rows)
        if 0 < missing < len(rows):
            return (f"column {col} has {missing} missing values: combining tables left gaps. "
                    "Fill them with 0 before adding or subtracting, e.g. a.sub(b, fill_value=0)")
    return None


def values_vary(result: dict | None) -> str | None:
    """Several rows with the SAME money value: a total copied onto every row
    instead of computed per group (seen in 2.3, q04 with rules off: every month
    had the all-time gross sales)."""
    if result is None or result.get("type") != "dataframe" or result["shape"][0] < 3:
        return None
    money = [(c, v) for c, v in _numeric_columns(result)
             if any(w in str(c).lower() for w in MONEY) and len(v) >= 3]
    # Only when EVERY money column is constant: one constant context column
    # (e.g. excluded_revenue next to varying net_revenue) is fine.
    if money and all(len(set(v)) == 1 for _, v in money):
        col, values = money[0]
        return (f"every row has the same {col} ({values[0]}): a total was probably copied "
                "to each row instead of computed per group")
    return None


def not_all_zero(result: dict | None) -> str | None:
    if result is None:
        return None
    if result.get("type") == "scalar" and _is_number(result["value"]) and result["value"] == 0:
        return ZERO
    numbers = [v for _, v in _named_values(result)]
    if numbers and all(v == 0 for v in numbers):
        return ZERO
    return None


def totals_not_negative(result: dict | None) -> str | None:
    if result is None:
        return None
    for name, v in _named_values(result):
        if _name_kind(name) == "non_negative" and v < 0:
            return f"{name} = {v} is negative, which is impossible for a total"
    # Single rows can be negative (e.g. net revenue of a product returned
    # more than sold within the data); the column's total cannot.
    for col, values in _numeric_columns(result):
        if _name_kind(col) == "non_negative" and sum(values) < 0:
            return f"column {col} adds up to {sum(values)}, a negative total"
    return None


def percentages_in_range(result: dict | None) -> str | None:
    if result is None:
        return None
    for name, v in _named_values(result):
        if _name_kind(name) == "percent" and not 0 <= v <= 100:
            return f"{name} = {v} is not a percentage from 0 to 100"
    for col, values in _numeric_columns(result):
        bad = next((v for v in values if not 0 <= v <= 100), None)
        if _name_kind(col) == "percent" and bad is not None:
            return f"column {col} has {bad}, not a percentage from 0 to 100"
    return None


BEFORE_RUN = [Check("columns_exist", columns_exist), Check("whole_days", whole_days)]
AFTER_RUN = [
    Check("result_is_set", result_is_set, essential=True),
    Check("result_type", result_type, essential=True),
    Check("values_are_plain", values_are_plain),
    Check("values_are_finite", values_are_finite),
    Check("not_empty", not_empty),
    Check("not_all_zero", not_all_zero),
    Check("money_not_missing", money_not_missing),
    Check("values_vary", values_vary),
    Check("totals_not_negative", totals_not_negative),
    Check("percentages_in_range", percentages_in_range),
]


def check_result(result: dict | None, *, rules_on: bool | None = True) -> str | None:
    """The first problem with `result`, or None."""
    failed = first_failure(run_checks(AFTER_RUN, result, rules_on=rules_on))
    return failed.message if failed else None


def problem_before_run(code: str, *, rules_on: bool | None = None) -> tuple[Problem | None, list[CheckResult]]:
    results = run_checks(BEFORE_RUN, code, rules_on=rules_on)
    failed = first_failure(results)
    if failed is None:
        return None, results
    return Problem("bug", failed.message.split(": not in")[0], failed.message), results


def problem_from_run(run: SandboxResult, *, rules_on: bool | None = None) -> tuple[Problem | None, list[CheckResult]]:
    """What the Analyst is told about a run (None: fine), and the checks that ran."""
    stdout = f"Printed output (end):\n{trim_tail(run.stdout, STDOUT_CHARS)}" if run.stdout.strip() else ""

    if run.status == "ok":
        results = run_checks(AFTER_RUN, run.result, rules_on=rules_on)
        failed = first_failure(results)
        if failed is None:
            return None, results
        details = "\n".join(p for p in [summarize_result(run.result), stdout] if p)
        return Problem("bug", f"ran, but {failed.message}", details), results

    if run.kind == "too_heavy":
        return Problem("too_heavy", f"{run.status}: {run.message}",
                       f"Peak memory {run.peak_memory_mb:.0f} MB, ran {run.duration_ms / 1000:.1f} s."), []

    if run.kind == "sandbox":
        return Problem("sandbox", f"the sandbox failed: {run.message}", trim_traceback(run.traceback)), []

    where = f" at line {run.line}: {run.source_line}" if run.line else ""
    summary = f"{run.error_type}{where}: {run.message}".strip()
    details = "\n".join(p for p in [trim_traceback(run.traceback), stdout] if p)
    return Problem("bug", " ".join(summary.split())[:300], details), []
