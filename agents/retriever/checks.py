"""The Retriever's after-checks (step 2.4), in the checks framework (2.3).

  names_exist   essential: every table, column, rule and definition named in
                the selection exists in data/dictionary.yaml. A selection
                with an invented name ('customer_table', 'sales_lines.Price')
                is sent back with the real names, never passed on.
  has_tables    a question that wasn't refused needs at least one table

With rules choosing from the dictionary, names_exist always passes; it guards
any selection that comes from elsewhere (a model, a hand-written plan).
"""

from difflib import get_close_matches

from agents.retriever.retriever import Retrieval
from data import dictionary
from rules.checks import Check, CheckResult, run_checks


def _suggest(name: str, real: list[str]) -> str:
    close = get_close_matches(name.lower(), [r.lower() for r in real], n=1, cutoff=0.6)
    return f" (did you mean {real[[r.lower() for r in real].index(close[0])]!r}?)" if close else ""


def unknown_names(r: Retrieval) -> list[str]:
    """Problems, one per invented name, each with the closest real name."""
    tables, rules, defs = dictionary.tables(), dictionary.load()["rules"], dictionary.definitions()
    problems = []
    for t in r.tables:
        if t not in tables:
            problems.append(f"table {t!r} does not exist{_suggest(t, list(tables))}")
    for t, cols in r.columns.items():
        if t not in tables:
            problems.append(f"table {t!r} does not exist{_suggest(t, list(tables))}")
            continue
        real = list(tables[t]["columns"])
        problems += [f"column {t}.{c} does not exist{_suggest(c, real)}"
                     for c in cols if c not in real]
    problems += [f"rule {n!r} does not exist" for n in r.rules if n not in rules]
    problems += [f"definition {n!r} does not exist{_suggest(n, list(defs))}"
                 for n in r.definitions if n not in defs]
    return problems


def names_exist(r: Retrieval) -> str | None:
    problems = unknown_names(r)
    if not problems:
        return None
    return "; ".join(problems) + ". Tables that exist: " + ", ".join(dictionary.tables())


def has_tables(r: Retrieval) -> str | None:
    if r.early_exit or r.tables:
        return None
    return "no table was chosen for a question that was not refused"


AFTER = [
    Check("names_exist", names_exist, essential=True),
    Check("has_tables", has_tables),
]


def check_retrieval(r: Retrieval, *, rules_on: bool | None = None) -> list[CheckResult]:
    return run_checks(AFTER, r, rules_on=rules_on)
