"""The question classifier and early exit (step 2.3): plain code, no model.

    c = classify("Which customers spent the most in 2011?")
    c.tags        ['customers', 'dates', 'sales']
    c.early_exit  None

    classify("What was our profit margin?").early_exit.message
    "The data has selling prices but no costs, ..."

Tags choose the data rules (prompt modules) each agent gets. Keywords come
from data/dictionary.yaml (the single source) and match WHOLE words or
phrases, case ignored: "net" does not match "internet", "age" does not match
"average". Two leanings, on purpose:
  - tag generously: an extra tag costs ~50 tokens of prompt; a missing one
    leaves out a rule the agent needed
  - exit early reluctantly: only when the question CLEARLY asks for data we
    don't have. Wrongly refusing a good question is the worst outcome; a
    reworded unanswerable question is still caught by the Planner later.
"""

import re
from dataclasses import dataclass, field
from functools import cache

from data import dictionary

YEAR = re.compile(r"(?<!\d)(19\d{2}|20\d{2})(?!\d)")


@dataclass(frozen=True)
class EarlyExit:
    reason: str            # key in dictionary.yaml 'unanswerable', e.g. "profit"
    message: str           # what the user is told
    matched: tuple[str, ...]


@dataclass
class Classification:
    tags: list[str]
    matched: dict[str, list[str]] = field(default_factory=dict)   # tag -> keywords found
    early_exit: EarlyExit | None = None


def keyword_pattern(keyword: str) -> re.Pattern:
    """Whole word or phrase: no letter, digit or hyphen right before or after."""
    words = r"\s+".join(re.escape(w) for w in keyword.lower().split())
    return re.compile(rf"(?<![\w-]){words}(?![\w-])", re.IGNORECASE)


@cache
def _rule_patterns() -> tuple[tuple[str, str, re.Pattern], ...]:
    """(tag, keyword, pattern) for every data rule keyword."""
    out = []
    for rule in dictionary.load()["rules"].values():
        for kw in rule.get("keywords", []):
            out.append((rule["tag"], str(kw), keyword_pattern(str(kw))))
    return tuple(out)


@cache
def _unanswerable_patterns() -> tuple[tuple[str, str, re.Pattern], ...]:
    out = []
    for reason, info in dictionary.load()["unanswerable"].items():
        for kw in info.get("keywords", []):
            out.append((reason, str(kw), keyword_pattern(str(kw))))
    return tuple(out)


def _coverage_years() -> tuple[int, int]:
    cov = dictionary.load()["dataset"]["coverage"]
    return int(cov["start"][:4]), int(cov["end"][:4])


def _early_exit(question: str) -> EarlyExit | None:
    reasons = dictionary.load()["unanswerable"]
    for reason, _kw, pattern in _unanswerable_patterns():
        if pattern.search(question):
            hits = tuple(k for r, k, p in _unanswerable_patterns() if r == reason and p.search(question))
            return EarlyExit(reason, reasons[reason]["reason"], hits)

    # Years: refuse only when EVERY year mentioned is outside the data.
    # "from 2005 to 2011" still has 2011 in it, so the Planner handles it.
    years = [int(y) for y in YEAR.findall(question)]
    first, last = _coverage_years()
    if years and all(y < first for y in years):
        return EarlyExit("out_of_range", reasons["out_of_range"]["reason"], tuple(map(str, years)))
    if years and all(y > last for y in years):
        return EarlyExit("future", reasons["future"]["reason"], tuple(map(str, years)))
    return None


def classify(question: str) -> Classification:
    matched: dict[str, list[str]] = {}
    for tag, kw, pattern in _rule_patterns():
        if pattern.search(question) and kw not in matched.get(tag, []):
            matched.setdefault(tag, []).append(kw)
    years = YEAR.findall(question)
    if years:
        matched.setdefault("dates", [])
        matched["dates"] += [y for y in years if y not in matched["dates"]]

    exit_ = _early_exit(question)
    if exit_:
        matched["unanswerable"] = list(exit_.matched)
    return Classification(tags=sorted(matched), matched=matched, early_exit=exit_)
