"""The number check (step 2.7, NFR-1): every number in a report's text must
come from code: the sandbox's result, the plan, or the data's coverage.

    unsupported("Net revenue in 2011 was £7.59M.", plan, result, question)  -> []
    unsupported("About 22% of lines had no customer.", plan, result, question) -> ['22%']

A number in the text matches a value when they agree at the precision the
text shows: "£7.59M" matches 7,590,460.61, "63%" matches 63.16, but "64%"
doesn't. A percentage may also match a fraction (0.1357 shown as 13.57%).

Also allowed: years and day numbers of the plan's period and the data's
coverage ("December 2011 has only 9 days of data"), numbers in the question
("top 5"), and the number of result rows. Numbers inside names taken from the
result ("PACK OF 72 RETROSPOT CAKE CASES") are not claims and are skipped.
"""

import re
from datetime import date

from agents.planner import Plan
from agents.writer.numbers import is_number
from agents.writer.report import rows_of
from data import dictionary

NUMBER = re.compile(r"(?<![\w.])(£)?(-?\d[\d,]*(?:\.\d+)?)\s?(K|M|bn|%|percent)?(?![\w])", re.IGNORECASE)
MULTIPLIER = {"k": 1e3, "m": 1e6, "bn": 1e9}


def _result_values(result: dict | None) -> tuple[list[float], list[str]]:
    """(numbers, names) in the result."""
    numbers, names = [], []
    if result is None:
        return numbers, names
    if result.get("type") == "scalar":
        values = [result["value"]]
    else:
        cols, rows = rows_of(result)
        values = [v for r in rows for v in r]
        names += [str(c) for c in cols]
    for v in values:
        if is_number(v):
            numbers.append(float(v))
        elif isinstance(v, str):
            names.append(v)
            try:
                numbers.append(float(v))        # a count sent as text, e.g. "226761"
            except ValueError:
                pass
    return numbers, names


def _context_numbers(plan: Plan, question: str, n_rows: int) -> set[float]:
    """Numbers the text may use without the result: dates, the question's own, the row count."""
    allowed = {float(n_rows)}
    cov = dictionary.load()["dataset"]["coverage"]
    days = [cov["start"], cov["end"]]
    if plan.filters and plan.filters.get("period"):
        days += [d.strip() for d in plan.filters["period"].split(" to ")]
    for d in days:
        x = date.fromisoformat(d)
        allowed |= {float(x.year), float(x.day)}
    allowed |= {float(y) for y in range(date.fromisoformat(cov["start"]).year,
                                         date.fromisoformat(cov["end"]).year + 1)}
    allowed |= {float(m.replace(",", "")) for m in re.findall(r"\d[\d,]*(?:\.\d+)?", question)}
    if plan.top_n:
        allowed.add(float(plan.top_n))
    return allowed


def _matches(shown: float, decimals: int, mult: float, percent: bool, value: float) -> bool:
    candidates = [value, abs(value)] + ([value * 100, abs(value) * 100] if percent else [])
    return any(round(c / mult, decimals) == round(shown, decimals) for c in candidates)


def unsupported(text: str, plan: Plan, result: dict | None, question: str) -> list[str]:
    """The numbers in `text` that no code produced."""
    numbers, names = _result_values(result)
    text = " ".join(text.split())
    for name in sorted((" ".join(n.split()) for n in names), key=len, reverse=True):
        if len(name) > 3 and name in text:                # names may contain digits
            text = text.replace(name, " ")
    _, rows = rows_of(result)
    allowed = _context_numbers(plan, question, len(rows))
    bad = []
    for m in NUMBER.finditer(text):
        pound, digits, unit = m.groups()
        shown = float(digits.replace(",", ""))
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        unit = (unit or "").lower()
        percent = unit in ("%", "percent")
        mult = MULTIPLIER.get(unit, 1.0)
        if not pound and not unit and decimals == 0 and shown in allowed:
            continue
        if any(_matches(shown, decimals, mult, percent, v) for v in numbers):
            continue
        bad.append(m.group(0).strip())
    return bad
