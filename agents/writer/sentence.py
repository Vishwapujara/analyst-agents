"""The 1-2 sentence answer from a template, no model (step 2.7, measured first).

    template_sentence(plan, result)
      'Net revenue in the United Kingdom in 2011 was £7,590,460.61
       (£7,903,113.43 gross sales minus £312,652.82 returns).'

Works from what a rule-based plan already knows: the metric, the answer key,
the filters, the grouping and the top N. Returns None when it can't write a
sentence that reads right (no metric, an unfamiliar result shape); those go
to the Writer model, whose numbers are then checked (numbers come from code).

Every number is written with numbers.show(), the same formatting as the
report's tables, so the number check can match it exactly.
"""

from datetime import date

from agents.planner import Plan
from agents.writer.numbers import label, show
from agents.writer.report import rows_of
from data import dictionary

GROUP_WORDS = {"product": ("product", "products"), "country": ("country", "countries"),
               "customer": ("customer", "customers"), "month": ("month", "months"),
               "day_of_week": ("day of the week", "days of the week")}
NAME_COLUMNS = {"product": "description", "country": "country", "customer": "customer_id",
                "month": "month", "day_of_week": "day_of_week"}
MAX_LISTED = 5
# How a measure reads as the subject of a sentence, when its label doesn't.
SUBJECTS = {"country_count": "the number of countries", "customer_count": "the number of customers",
            "order_count": "the number of orders", "product_count": "the number of products",
            "retention_pct": "retention", "return_rate_pct": "the return rate"}
PLURAL = ("gross_sales", "units_sold", "gross_units", "returned_units", "new_customers")
# Answers that are "gross minus returns", so the breakdown explains them.
NET = ("net_revenue", "units_sold")


def _coverage_end() -> date:
    return date.fromisoformat(dictionary.load()["dataset"]["coverage"]["end"])


def period_words(period: str | None) -> str:
    """'2011-01-01 to 2011-12-09' -> 'in 2011'; '2011-12-01 to 2011-12-09' -> 'in December 2011'."""
    if not period:
        return ""
    start, end = (date.fromisoformat(p.strip()) for p in period.split(" to "))
    year_end = date(start.year, 12, 31)
    if (start.month, start.day) == (1, 1) and end.year == start.year and end in (year_end, _coverage_end()):
        return f"in {start.year}"
    if start.day == 1 and (end.year, end.month) == (start.year, start.month):
        return f"in {start:%B %Y}"
    return f"from {start:%-d %B %Y} to {end:%-d %B %Y}"


def where_words(plan: Plan) -> str:
    f = plan.filters or {}
    parts = []
    if f.get("country"):
        c = f["country"]
        parts.append(f"outside {_the(c[4:])}" if c.startswith("not ") else f"in {_the(c)}")
    if f.get("period"):
        parts.append(period_words(f["period"]))
    return " ".join(p for p in parts if p)


def _the(country: str) -> str:
    return f"the {country}" if country in ("United Kingdom", "USA", "Netherlands", "Channel Islands",
                                           "United Arab Emirates", "Czech Republic", "West Indies") else country


def _subject(plan: Plan) -> str:
    return SUBJECTS.get(plan.answer) or label(plan.answer).lower().removesuffix(" (%)")


def _verb(plan: Plan) -> str:
    return "were" if plan.answer in PLURAL else "was"


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _name(group: str, value) -> str:
    """How a row is named: 'November 2011', 'Customer 18102', a product's description."""
    if group == "month":
        try:
            return f"{date.fromisoformat(str(value)[:7] + '-01'):%B %Y}"
        except ValueError:
            return str(value)
    if group == "customer":
        return f"customer {show('customer_id', value)}"
    return str(value)


def _partial() -> str | None:
    from agents.writer.report import partial_month
    return partial_month()


def _breakdown(answer: str, values: dict) -> str:
    """'(£7.9M gross sales minus £0.3M returns)' when the parts are there."""
    if answer not in NET:
        return ""
    gross = next((k for k in ("gross_sales", "gross_units") if k in values), None)
    minus = next((k for k in ("returns_value", "returned_units") if k in values), None)
    if gross and minus:
        word = "returns" if minus == "returns_value" else "returned units"
        return f" ({show(gross, values[gross])} {label(gross).lower()} minus {show(minus, values[minus])} {word})"
    return ""


def template_sentence(plan: Plan, result: dict | None) -> str | None:
    if plan.source != "rules" or not plan.answer or result is None:
        return None
    if plan.answer.startswith("share"):     # a share OF WHAT: the template doesn't know the segment
        return None
    where = where_words(plan)
    where = f" {where}" if where else ""
    kind_ = result.get("type")

    if kind_ in ("json", "scalar") and not plan.group:                 # one number
        values = result["value"] if kind_ == "json" else {plan.answer: result["value"]}
        if not isinstance(values, dict) or plan.answer not in values:
            return None
        return (f"{_cap(_subject(plan))}{where} {_verb(plan)} "
                f"{show(plan.answer, values[plan.answer])}{_breakdown(plan.answer, values)}.")

    if kind_ != "dataframe" or plan.group not in GROUP_WORDS:
        return None
    cols, rows = rows_of(result)
    name_col, value_col = NAME_COLUMNS[plan.group], plan.answer
    if name_col not in cols or value_col not in cols or not rows:
        return None
    one, many = GROUP_WORDS[plan.group]
    named = [(_name(plan.group, r[cols.index(name_col)]), r[cols.index(value_col)]) for r in rows]

    if plan.top_n == 1:                                                 # "which X ... the most"
        name, v = named[0]
        return f"{_cap(name)} had the highest {_subject(plan)}{where}: {show(value_col, v)}."
    if plan.top_n:                                                      # top N
        listed = ", ".join(f"{n} ({show(value_col, v)})" for n, v in named[:MAX_LISTED])
        more = "; the rest are in the table below" if len(named) > MAX_LISTED else ""
        return f"The top {len(named)} {many} by {_subject(plan)}{where} were {listed}{more}."
    # a breakdown (e.g. per month): the highest and the lowest, the table has the rest.
    # A cut-short month is left out of the comparison and said so: Dec 2011 has 9 days.
    partial = _name("month", _partial()) if plan.group == "month" and _partial() else None
    compared = [(n, v) for n, v in named if n != partial]
    if len(compared) < 2:
        return None
    hi = max(compared, key=lambda x: x[1])
    lo = min(compared, key=lambda x: x[1])
    left_out = (f" {partial} has only {_coverage_end().day} days of data, so it is left out "
                f"of this comparison.") if partial in [n for n, _ in named] else ""
    return (f"{_cap(_subject(plan))} by {one}{where} {_verb(plan)} highest in {hi[0]} "
            f"({show(value_col, hi[1])}) and lowest in {lo[0]} ({show(value_col, lo[1])}); "
            f"every {one} is in the table below.{left_out}")
