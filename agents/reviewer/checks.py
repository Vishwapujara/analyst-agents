"""The Reviewer's rules (step 2.6): checks of the RESULT against the PLAN.

The Analyst's checks ask "is this result impossible?" (empty, inf, negative).
These ask "does it match what the plan asked for?" They look at the result,
not the code's wording (build plan 2.6: prefer checking results over
pattern-matching code), so the same bug is caught however it was written.

  answer_present     the plan's answer key/column is in the result
  group_columns_present  a table names its groups as the plan did
  top_n_rows         "top 5" gives 5 rows, highest first
  parts_add_up       net = gross - returns on every row (catches "gross
                     reported as net", planted in q01 and q05)
  groups_are_real    every customer_id / country in the result exists in the
                     data: missing IDs grouped as one "customer" (-1,
                     'Unknown', NaN) are not a customer
  filters_respected  the plan's country filter holds in the result's rows
                     ("outside the UK" with the UK in it), and months stay
                     inside the plan's period

Measured on evals/reviewer_cases.yaml (evals/reviewer_check.py) before the
Reviewer model existed: see docs/design.md ADR-13.
"""

import math
from dataclasses import dataclass
from functools import cache

from agents.planner import Plan
from data import dictionary
from data.paths import table_path
from rules.checks import Check, CheckResult, run_checks

TOLERANCE = 0.005          # relative, for money arithmetic
GROSS_NAMES = ("gross_sales", "revenue", "gross")


@dataclass
class Review:
    """Everything the Reviewer is given: never the raw data."""
    question: str
    plan: Plan
    code: str
    result: dict | None


# --- reading a result ------------------------------------------------------------

def _rows(result: dict | None) -> list[dict]:
    """The result as a list of {name: value} rows (a dict result is one row)."""
    if result is None:
        return []
    if result.get("type") == "dataframe":
        return [dict(zip(result["columns"], r)) for r in result["rows"]]
    if result.get("type") == "json" and isinstance(result["value"], dict):
        return [result["value"]]
    return []


def _names(result: dict | None) -> list[str]:
    if result is None:
        return []
    if result.get("type") == "dataframe":
        return [str(c) for c in result["columns"]]
    if result.get("type") == "json" and isinstance(result["value"], dict):
        return [str(k) for k in result["value"]]
    return []


def _number(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return None if math.isnan(v) else float(v)


def _missing(v) -> bool:
    return v is None or (isinstance(v, float) and math.isnan(v))


# --- what the data allows ----------------------------------------------------------

@cache
def known_countries() -> frozenset[str]:
    return frozenset(dictionary.load()["tables"]["sales_lines"]["columns"]["country"]["values"])


@cache
def known_customers() -> frozenset[int] | None:
    """Every real customer_id (None if the data isn't built: then skip)."""
    path = table_path("sales_lines")
    if not path.exists():
        return None
    import pandas as pd
    ids = pd.read_parquet(path, columns=["customer_id"])["customer_id"].dropna()
    return frozenset(int(x) for x in ids.unique())


# --- the checks ----------------------------------------------------------------------

def answer_present(r: Review) -> str | None:
    want = r.plan.answer
    if not want or r.result is None or r.result.get("type") == "scalar":
        return None
    if want not in _names(r.result):
        return (f"the plan's answer is {want!r}, but the result has only {_names(r.result)}: "
                f"name the answer {want!r}")
    return None


def group_columns_present(r: Review) -> str | None:
    """A table must name its groups as the plan did: the Writer and the
    scorer look them up by name (q05, Dec 27: `month` came back as
    `invoice_date` because a rename after reset_index() did nothing)."""
    if r.result is None or r.result.get("type") != "dataframe" or not r.plan.group_columns:
        return None
    names = _names(r.result)
    missing = [c for c in r.plan.group_columns if c not in names]
    if missing:
        return (f"the plan groups by {missing}, but the result has no such column (it has {names}): "
                f"name the group column {missing[0]!r}")
    return None


def top_n_rows(r: Review) -> str | None:
    n, rows = r.plan.top_n, _rows(r.result)
    if not n or r.result is None or r.result.get("type") != "dataframe":
        return None
    if len(rows) != n:
        return f"the plan asks for the top {n}, the result has {len(rows)} rows"
    values = [_number(row.get(r.plan.answer)) for row in rows]
    if all(v is not None for v in values) and values != sorted(values, reverse=True):
        return f"the top {n} is not sorted by {r.plan.answer}, highest first"
    return None


def parts_add_up(r: Review) -> str | None:
    for i, row in enumerate(_rows(r.result)):
        gross_name = next((g for g in GROSS_NAMES if g in row), None)
        if not gross_name or "net_revenue" not in row or "returns_value" not in row:
            return None
        net, gross, ret = (_number(row["net_revenue"]), _number(row[gross_name]),
                           _number(row["returns_value"]) or 0.0)
        if net is None or gross is None:
            continue
        if abs(net - (gross - ret)) > TOLERANCE * max(abs(gross), 1.0):
            where = f" (row {i + 1})" if len(_rows(r.result)) > 1 else ""
            return (f"net_revenue {net:,.2f} is not {gross_name} {gross:,.2f} minus "
                    f"returns_value {ret:,.2f}{where}: net revenue must subtract the returns")
    return None


def groups_are_real(r: Review) -> str | None:
    rows = _rows(r.result)
    if not rows:
        return None
    if "customer_id" in rows[0]:
        known = known_customers()
        bad = [row["customer_id"] for row in rows
               if _missing(row["customer_id"])
               or (known is not None and _as_id(row["customer_id"]) not in known)]
        if bad:
            return (f"customer_id {bad[0]!r} is not a real customer: rows with no customer ID "
                    "must be dropped, never grouped as one customer")
    if "country" in rows[0]:
        bad = [row["country"] for row in rows if row["country"] not in known_countries()]
        if bad:
            return f"country {bad[0]!r} is not a country in the data"
    return None


def _as_id(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def filters_respected(r: Review) -> str | None:
    rows = _rows(r.result)
    country = r.plan.filters.get("country") if r.plan.filters else None
    if country and rows and "country" in rows[0]:
        excluded = country.startswith("not ")
        value = country.removeprefix("not ")
        for row in rows:
            if excluded and row["country"] == value:
                return f"the plan excludes {value!r}, but the result includes it"
            if not excluded and row["country"] != value:
                return f"the plan asks only for {value!r}, but the result includes {row['country']!r}"
    period = r.plan.filters.get("period") if r.plan.filters else None
    if period and rows and "month" in rows[0]:
        start, end = (p.strip()[:7] for p in period.split(" to "))
        outside = [row["month"] for row in rows if not start <= str(row["month"])[:7] <= end]
        if outside:
            return f"month {outside[0]} is outside the plan's period {period}"
    return None


CHECKS = [
    Check("answer_present", answer_present),
    Check("group_columns_present", group_columns_present),
    Check("top_n_rows", top_n_rows),
    Check("parts_add_up", parts_add_up),
    Check("groups_are_real", groups_are_real),
    Check("filters_respected", filters_respected),
]


def review_rules(r: Review, *, rules_on: bool | None = None) -> list[CheckResult]:
    return run_checks(CHECKS, r, rules_on=rules_on)
