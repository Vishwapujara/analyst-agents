"""The rule-based planner (step 2.5): a plan from rules, no model.

    p = plan("What was total revenue in the UK in 2011?")
    p.metric       'revenue'
    p.filters      {'country': 'United Kingdom', 'period': '2011-01-01 to 2011-12-09'}
    p.steps        ["gross_sales = sum of sales_lines.revenue (only rows where country is
                    'United Kingdom' and invoice_date is from 2011-01-01 to 2011-12-09)", ...]
    p.answer       'net_revenue'
    p.unsure       []          empty = the rules are confident

Why rules: without a plan the Analyst got 6/10 twice (2.5): it read "revenue
means net" in its prompt and still summed gross sales. A plan step ("net =
gross - returns") is followed; a rule in the prompt is only advice. And the
steps for a metric never change, so code can write them: this is a SEMANTIC
LAYER (as in dbt, Cube, LookML): metrics defined once (data/dictionary.yaml,
`metrics`), and a question becomes metric + grouping + filters + top N.

How a question becomes a plan, each part by rules:
  metric    the first metric in the dictionary whose keyword is in the question
  group     "which month", "top 5 products", "per customer", "monthly"
  top N     "top 10", "which 5 products"; "which month" / "the most" -> 1
  filters   country (adapters: "UK" -> 'United Kingdom'; "outside the UK"
            excludes it), period ("2011" -> 2011-01-01 to 2011-12-09, partial),
            a segment ("no customer ID" -> customer_id is missing)
  share     "share of / percentage of" + a segment -> the metric twice, then a %
  steps     the metric's recipe with {where} and {per} filled in

UNSURE (the plan is not trusted; a fallback must handle it):
  no_metric           no metric keyword in the question
  several_periods     more than one period, and the metric is not retention
  needs_two_years     retention without two years to compare
  group_not_supported a grouped ratio (e.g. retention per country)
  condition           "only one order", "more than one country": a condition on
                      each customer or product that no recipe handles
  relative_period     "last year", "recently": relative to a date the data doesn't have
"""

import re
from dataclasses import dataclass, field
from datetime import timedelta

from agents.retriever import definition_parts, definition_tables
from data import dictionary
from rules import adapters
from rules.classifier import keyword_pattern

MONTHS = ("jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|"
          "sep|sept|september|oct|october|nov|november|dec|december")
MONTH_YEAR = re.compile(rf"\b({MONTHS})\s+((?:19|20)\d{{2}})\b", re.IGNORECASE)
YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
TOP_N = re.compile(r"\btop\s+(\d+)\b|\b(?:which|what|the)\s+(\d+)\s+\w+", re.IGNORECASE)
SHARE = re.compile(r"\b(share|percentage|percent|proportion|fraction)\s+of\b|%\s*of\b", re.IGNORECASE)
MOST = re.compile(r"\b(most|highest|best|largest|biggest|top)\b", re.IGNORECASE)
# "only one order", "more than one country": a condition on each customer or
# product (a HAVING clause). No recipe handles it; found on q20 (2.5), where the
# customer-count recipe would have silently counted ALL customers
CONDITION = re.compile(r"\b(only|exactly|more\s+than|at\s+least|fewer\s+than|less\s+than|over|under)"
                       r"\s+(one|two|three|\d+)\b", re.IGNORECASE)
# "last year", "this month": relative to when? The data ends on 2011-12-09, so
# "last year" could mean 2010 or 2025. Found on t06 (2.5): the plan silently
# dropped it and would have summed ALL the data
RELATIVE = re.compile(r"\b(last|this|next|previous|past|current)\s+(\w+\s+)?(year|month|quarter|week|day)s?\b"
                      r"|\b(recently|lately|today|yesterday|ytd|year\s+to\s+date)\b", re.IGNORECASE)
EXCLUDE = r"(?:outside|excluding|except|other\s+than|apart\s+from|not\s+in|besides)\s+(?:the\s+)?"

# group name -> (words that name it, how the plan says it, result columns)
GROUPS = {
    "month": (["month", "months", "monthly"],
              "calendar month of invoice_date (as text 'YYYY-MM')", ["month"]),
    "day_of_week": (["day of the week", "weekday", "day of week"],
                    "day of the week of invoice_date (the day name, e.g. 'Thursday')", ["day_of_week"]),
    "country": (["country", "countries"], "country", ["country"]),
    "product": (["product", "products", "item", "items"],
                "stock_code (keep its description)", ["stock_code", "description"]),
    "customer": (["customer", "customers", "client", "clients", "buyer", "buyers"],
                 "customer_id", ["customer_id"]),
}
GROUP_TRIGGER = r"(?:which|what|top\s+\d+|each|by|per|every|\d+)\s+(?:\w+\s+)?"

# segments for "share of ... from <segment>": words -> (name, condition)
SEGMENTS = {
    "missing_customer": (["no customer id", "without a customer id", "missing customer id",
                          "no customer ids", "guest", "guests", "unregistered"],
                         "customer_id is missing"),
}


@dataclass
class Plan:
    question: str
    metric: str | None = None
    definitions: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    group: str | None = None
    group_columns: list[str] = field(default_factory=list)
    top_n: int | None = None
    filters: dict[str, str] = field(default_factory=dict)     # for the report
    steps: list[str] = field(default_factory=list)
    answer: str | None = None                                 # the key/column holding the answer
    output: str = ""                                          # the result contract for the Analyst
    assumptions: list[str] = field(default_factory=list)
    changes: list[adapters.Change] = field(default_factory=list)   # adapters' edits, recorded
    unsure: list[str] = field(default_factory=list)               # why the RULES could not plan it
    # set when the model Planner was used (agents/planner/model_planner.py)
    source: str = "rules"                                         # rules | model
    refusal: str | None = None        # the data the question needs that we don't have
    failed: str | None = None         # no valid plan after the retry
    problems: list[str] = field(default_factory=list)             # what the checks sent back
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


def _has(words: list[str], text: str) -> list[str]:
    return [w for w in words if keyword_pattern(w).search(text)]


def find_metric(question: str) -> str | None:
    for name, m in dictionary.load()["metrics"].items():
        if _has([str(k) for k in m["keywords"]], question):
            return name
    return None


def find_group(question: str) -> str | None:
    q = question.lower()
    if re.search(r"\bmonthly\b", q):
        return "month"
    for name, (words, _, _) in GROUPS.items():
        for w in words:
            if re.search(rf"\b{GROUP_TRIGGER}{re.escape(w)}\b", q):
                return name
    return None


def find_top_n(question: str, group: str | None) -> int | None:
    if group is None:
        return None
    m = TOP_N.search(question)
    if m:
        return int(m.group(1) or m.group(2))
    singular = [w for w in GROUPS[group][0] if not w.endswith("s")]
    if re.search(rf"\b(which|what)\s+(\w+\s+)?({'|'.join(map(re.escape, singular))})\b", question, re.I) \
            or re.search(r"\bwho\s+is\b", question, re.I):
        return 1
    if MOST.search(question) and not re.search(r"\b(each|every|per|by|monthly|show)\b", question, re.I):
        return 1
    return None


def _country_names() -> dict[str, str]:
    """Every way a country can be written in a question -> its value in the data."""
    names = {c.lower(): c for c in dictionary.tables()["sales_lines"]["columns"]["country"]["values"]}
    names.update(adapters.COUNTRY_NAMES)
    names.pop("unspecified", None)
    return names


def _country_pattern(written: str) -> re.Pattern:
    """Short codes (US, UK, UAE, RSA) only in capitals: "bought from us" is not
    the USA (2.5: q18 counted only American customers, 4 instead of 4,214)."""
    if len(written.replace(".", "")) <= 3:
        return re.compile(rf"(?<![\w-]){re.escape(written.upper())}(?![\w-])")
    return keyword_pattern(written)


def find_country(question: str) -> tuple[str, str, bool] | None:
    """(as written, value in the data, excluded?) for the first country mentioned."""
    names = _country_names()
    for written in sorted(names, key=len, reverse=True):   # "united kingdom" before "uk"
        m = _country_pattern(written).search(question)
        if m:
            value = names[written]   # the data's spelling ('germany' -> 'Germany', found by a test)
            before = question[:m.start()]
            excluded = bool(re.search(EXCLUDE + r"$", before, re.IGNORECASE))
            return m.group(0), value, excluded
    return None


def find_periods(question: str) -> list[str]:
    """Period mentions, as written: 'December 2011', then lone years."""
    found = [m.group(0) for m in MONTH_YEAR.finditer(question)]
    rest = MONTH_YEAR.sub(" ", question)
    return found + YEAR.findall(rest)


def find_segment(question: str) -> tuple[str, str] | None:
    for name, (words, condition) in SEGMENTS.items():
        if _has(words, question):
            return name, condition
    return None


def _fill(steps: list[str], **values: str) -> list[str]:
    return [s.format(**values) for s in steps]


def plan(question: str) -> Plan:
    p = Plan(question)
    p.metric = find_metric(question)
    if p.metric is None:
        p.unsure.append("no_metric")
        return p
    m = dictionary.load()["metrics"][p.metric]
    p.answer = m["answer"]
    if CONDITION.search(question):
        p.unsure.append("condition")
    if RELATIVE.search(question):
        p.unsure.append("relative_period")
    p.definitions = definition_parts(p.metric)
    p.tables = definition_tables(p.metric)
    p.group = find_group(question)
    p.top_n = find_top_n(question, p.group)

    conditions: list[str] = []
    country = find_country(question)
    if country:
        written, value, excluded = country
        if value != written:
            p.changes.append(adapters.Change("country", written, value, "the data's spelling"))
        conditions.append(f"country is {'not ' if excluded else ''}'{value}'")
        p.filters["country"] = ("not " if excluded else "") + value

    date = m.get("date", "invoice_date")   # what {where} and {per} are about
    periods = find_periods(question)
    y1 = y2 = ""
    if p.metric == "retention":
        years = sorted({int(y) for y in YEAR.findall(question)})
        if len(years) != 2:
            p.unsure.append("needs_two_years")
        else:
            y1, y2 = map(str, years)
            p.filters["years"] = f"{y1} and {y2}"
    elif len(periods) > 1:
        p.unsure.append("several_periods")
    elif periods:
        period, change = adapters.normalize_period(periods[0], rules_on=True)
        if period is None:
            p.unsure.append("period_outside_data")
        else:
            # half-open: >= start and < the day AFTER the end. invoice_date has times,
            # so "<= 2011-12-09" means midnight and drops the rest of 9 Dec (2.5:
            # q11 lost 1 product, q22 lost 1 new customer)
            after = period.end + timedelta(days=1)
            conditions.append(f"{date} >= '{period.start}' and {date} < '{after}'")
            p.filters["period"] = f"{period.start} to {period.end}"
            if change:
                p.changes.append(change)
            if period.partial:
                p.assumptions.append(period.note)

    where = f" (only rows where {' and '.join(conditions)})" if conditions else ""
    per = ""
    if p.group:
        _, said, cols = GROUPS[p.group]
        said = said.replace("invoice_date", date)
        p.group_columns = cols
        per = f" per {said}"
        if p.metric in ("retention", "return_rate", "average_order_value") and p.group != "month":
            p.unsure.append("group_not_supported")
        if p.group == "customer" and p.metric == "revenue":
            p.definitions.insert(0, "customer_spend")

    steps = _fill(m["steps"], where=where, per=per, y1=y1, y2=y2)
    segment = find_segment(question)
    shown = list(m["shows"])

    if SHARE.search(question) and segment and p.metric != "retention" and not p.group:
        name, condition = segment
        seg_where = f" (only rows where {' and '.join(conditions + [condition])})"
        seg_steps = _fill(m["steps"], where=seg_where, per="", y1=y1, y2=y2)
        p.steps = ([f"For ALL rows{where}:"] + [f"  {s}" for s in steps]
                   + [f"For the {name.replace('_', ' ')} rows only{seg_where}:"]
                   + [f"  {s}" for s in seg_steps]
                   + [f"share_pct = {p.answer} of the {name.replace('_', ' ')} rows / "
                      f"{p.answer} of ALL rows * 100"])
        p.filters["segment"] = condition
        p.output = (f"a dict with keys share_pct, {name}_{p.answer} and total_{p.answer}")
        p.answer = "share_pct"
        return p

    p.steps = steps
    if p.group == "customer":   # the missing_customers rule, as a step: once, first
        p.steps.insert(0, "drop rows with a missing customer_id from every table, and report "
                          "how many sales lines and how much gross sales were dropped")
    if p.group:
        if len(p.tables) > 1:   # parts from several tables (was: several steps; 2.5, new_customer)
            p.steps.append(f"combine the parts into one table per {said.split(' (')[0]}, "
                           f"filling missing values with 0")
        cols = ", ".join(p.group_columns + shown + [p.answer])
        if p.top_n is None and p.group in ("month", "day_of_week"):
            # "each month", "monthly": a time series, in time order (not a ranking)
            p.steps.append(f"sort by {p.group_columns[0]}")
            p.output = f"a DataFrame with columns {cols}, one row per {p.group}, sorted by {p.group_columns[0]}"
        else:
            top = f", keep the top {p.top_n}" if p.top_n else ""
            p.steps.append(f"sort by {p.answer}, highest first{top}")
            p.output = (f"a DataFrame with columns {cols}, sorted by {p.answer} highest first"
                        + (f", only the top {p.top_n}" if p.top_n else ""))
    else:
        p.output = f"a dict with keys {', '.join([p.answer] + shown)}"
    return p
