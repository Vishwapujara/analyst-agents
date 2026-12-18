"""Adapters between agents (step 2.3): reshape one agent's output into what
the next one needs, in code.

Only changes that are CERTAIN and keep the MEANING:
    "UK"            -> 'United Kingdom'   (a fixed list of names, no guessing)
    "2011"          -> 2011-01-01 .. 2011-12-09, partial (the data ends 9 Dec 2011)
    "December 2011" -> 2011-12-01 .. 2011-12-09, partial

Anything that needs a guess ("Brit", an unapproved definition, a column
named Price) is NOT changed here: the agent gets it back with the reason.
Every change is returned as a Change, so the run records what was changed.
Used on the Planner's plan (2.5); tested here.
"""

import calendar
import re
from dataclasses import dataclass
from datetime import date

from data import dictionary
from rules import switch

# Names people use -> the value in the data. Each target is checked against
# the real data in tests/rules/test_rules_layer.py.
COUNTRY_NAMES = {
    "uk": "United Kingdom", "u.k.": "United Kingdom", "united kingdom": "United Kingdom",
    "great britain": "United Kingdom", "britain": "United Kingdom", "england": "United Kingdom",
    "ireland": "EIRE", "eire": "EIRE", "republic of ireland": "EIRE",
    "usa": "USA", "us": "USA", "u.s.": "USA", "u.s.a.": "USA", "united states": "USA",
    "united states of america": "USA", "america": "USA",
    "south africa": "RSA", "rsa": "RSA",
    "uae": "United Arab Emirates", "south korea": "Korea", "czechia": "Czech Republic",
    "holland": "Netherlands", "the netherlands": "Netherlands",
}

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})


@dataclass(frozen=True)
class Change:
    field: str
    before: str
    after: str
    reason: str


@dataclass(frozen=True)
class Period:
    start: date
    end: date            # inclusive
    partial: bool        # the data covers only part of the period asked for
    note: str = ""


def normalize_country(value: str, *, rules_on: bool | None = None) -> tuple[str, Change | None]:
    """'UK' -> 'United Kingdom'. Unknown names are returned unchanged (no guessing)."""
    if not (switch.enabled() if rules_on is None else rules_on):
        return value, None
    target = COUNTRY_NAMES.get(value.strip().lower())
    if target is None or target == value:
        return value, None
    return target, Change("country", value, target, f"the data spells it '{target}'")


def _coverage() -> tuple[date, date]:
    cov = dictionary.load()["dataset"]["coverage"]
    return date.fromisoformat(cov["start"]), date.fromisoformat(cov["end"])


def normalize_period(value: str, *, rules_on: bool | None = None) -> tuple[Period | None, Change | None]:
    """'2011', 'December 2011', 'Dec 2011', '2011-12' -> exact dates, clipped to the data.

    Returns (None, None) for anything else (e.g. 'last quarter'): that needs
    a decision, so it stays with the Planner. Also (None, None) for a period
    entirely outside the data: that's the early exit's job, not a guess here.
    """
    if not (switch.enabled() if rules_on is None else rules_on):
        return None, None
    text = value.strip().lower()
    if m := re.fullmatch(r"(\d{4})", text):
        y = int(m[1])
        start, end = date(y, 1, 1), date(y, 12, 31)
    elif m := re.fullmatch(r"([a-z]+)\.?\s+(\d{4})", text):
        if m[1] not in MONTHS:
            return None, None
        y, mo = int(m[2]), MONTHS[m[1]]
        start, end = date(y, mo, 1), date(y, mo, calendar.monthrange(y, mo)[1])
    elif m := re.fullmatch(r"(\d{4})-(\d{2})", text):
        y, mo = int(m[1]), int(m[2])
        if not 1 <= mo <= 12:
            return None, None
        start, end = date(y, mo, 1), date(y, mo, calendar.monthrange(y, mo)[1])
    else:
        return None, None

    first, last = _coverage()
    if end < first or start > last:
        return None, None
    clipped = Period(max(start, first), min(end, last), partial=start < first or end > last)
    if clipped.partial:
        clipped = Period(clipped.start, clipped.end, True,
                         f"the data covers only {clipped.start} to {clipped.end} of {value.strip()}")
    after = f"{clipped.start} to {clipped.end}" + (" (partial)" if clipped.partial else "")
    return clipped, Change("period", value, after, clipped.note or "exact dates")
