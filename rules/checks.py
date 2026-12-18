"""The checks framework (step 2.3): one SHAPE for every check, not one set of
rules for every agent.

Each agent declares its own lists, e.g. the Analyst:

    BEFORE_RUN = [Check("columns_exist", columns_exist)]
    AFTER_RUN  = [Check("result_is_set", ..., essential=True), Check("not_empty", ...)]

and runs them with run_checks(). Every check:
  - takes one value (code, a result, a plan...) and returns None when it
    passes, or a message saying what is wrong, in words the agent can act on
  - is recorded (name, passed, message), so a trace shows which rules ran (2.9)

Essential checks always run. The others are "rules" and are skipped when the
rules layer is switched off (rules/switch.py), for the with/without comparison.
"""

from dataclasses import dataclass
from typing import Any, Callable

from rules import switch


@dataclass(frozen=True)
class Check:
    name: str
    fn: Callable[[Any], str | None]
    essential: bool = False   # True: part of the agent's contract, runs even with rules off


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    message: str | None = None


def run_checks(checks: list[Check], value: Any, *, rules_on: bool | None = None) -> list[CheckResult]:
    """Run every check (cheap, and the trace should show all of them)."""
    rules_on = switch.enabled() if rules_on is None else rules_on
    results = []
    for check in checks:
        if not (check.essential or rules_on):
            continue
        message = check.fn(value)
        results.append(CheckResult(check.name, message is None, message))
    return results


def first_failure(results: list[CheckResult]) -> CheckResult | None:
    return next((r for r in results if not r.passed), None)
