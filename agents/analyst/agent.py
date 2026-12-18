"""The Analyst agent (step 2.2): write pandas code, run it in the sandbox,
fix it when it fails, and stop with a result or a clear reason.

    from agents.analyst import AnalystTask, run_analyst
    out = run_analyst(AnalystTask(question=..., steps=[...], tables=[...]))
    out.status    # ok | failed
    out.result    # the sandbox's full `result` (for the Reviewer and Writer)

Our own loop, not a framework's (ADR-4, decided in 2.2): we decide exactly
what each call sends (the context budget), every call goes through the model
layer (provider from config, tokens and cost logged), and the loop is easy to
test with a scripted model.

    write code --> columns exist? --> run in sandbox --> ok and sane? --> done
        ^               | no                                | no
        +---- fix call (at most 3) <------------------------+ latest code + problem
                                          + its kind + one line per earlier problem

The checks before and after running are the Analyst's own (checks.py), run
through the rules layer's checks framework; with the rules switched off,
only the essential ones run.
"""

import re
import time
from dataclasses import dataclass, field
from typing import Callable

from agents.analyst.checks import problem_before_run, problem_from_run
from agents.analyst.prompt import (AnalystTask, Problem, estimate_tokens,
                                   first_messages, fix_messages)
from agents.model_layer import CallLog, complete
from mcp_servers.sandbox import runner
from mcp_servers.sandbox.runner import SandboxResult
from rules import switch
from rules.checks import CheckResult

MAX_FIXES = 3              # NFR-12: at most 3 fix attempts after the first try
FIX_REASONING = "low"      # fixing an error needs less thinking than the first plan

CODE_BLOCK = re.compile(r"```[ \t]*(?:python|py)?[ \t]*\n(.*?)```", re.DOTALL | re.IGNORECASE)


@dataclass
class Attempt:
    number: int                       # 1 = first try, 2.. = fixes
    reply: str                        # the model's full reply
    code: str | None
    run: SandboxResult | None         # full sandbox output, untrimmed
    problem: Problem | None
    prompt_tokens_estimate: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    model_ms: int
    sandbox_ms: int
    checks: list[CheckResult] = field(default_factory=list)   # rule checks that ran (for tracing)


@dataclass
class AnalystResult:
    status: str                       # ok | failed
    task: AnalystTask
    attempts: list[Attempt] = field(default_factory=list)
    reason: str | None = None         # why it failed

    @property
    def final(self) -> Attempt | None:
        return self.attempts[-1] if self.attempts else None

    @property
    def code(self) -> str | None:
        return self.final.code if self.final else None

    @property
    def result(self) -> dict | None:
        return self.final.run.result if self.final and self.final.run else None

    @property
    def stdout(self) -> str:
        return self.final.run.stdout if self.final and self.final.run else ""

    @property
    def fixes(self) -> int:
        return max(0, len(self.attempts) - 1)

    @property
    def input_tokens(self) -> int:
        return sum(a.input_tokens for a in self.attempts)

    @property
    def output_tokens(self) -> int:
        return sum(a.output_tokens for a in self.attempts)

    @property
    def cost_usd(self) -> float:
        return sum(a.cost_usd for a in self.attempts)


def extract_code(reply: str) -> str | None:
    """The code from the reply's ```python block (the last one, if several)."""
    blocks = [b for b in CODE_BLOCK.findall(reply or "") if b.strip()]
    return blocks[-1].strip() + "\n" if blocks else None


def _no_code_problem(reply: str, finish_reason: str | None) -> Problem:
    if finish_reason == "length":
        return Problem("format", "the reply was cut off before the code block ended",
                       "Write shorter code: no comments or explanations.")
    return Problem("format", "the reply had no ```python code block", "")


def _repeat_problem(earlier: Attempt) -> Problem:
    p = earlier.problem
    return Problem(p.kind, f"the same code as attempt {earlier.number} again: {p.summary}",
                   f"{p.details}\nThis exact code already failed. Change it; do not send it again."
                   .strip())


def run_analyst(
    task: AnalystTask,
    *,
    run_code: Callable[[str], SandboxResult] = runner.run,
    max_fixes: int = MAX_FIXES,
    profile: str | None = None,
    run_id: str | None = None,
    log: CallLog | None = None,
    model: Callable = complete,
    rules_on: bool | None = None,
) -> AnalystResult:
    """Answer `task` with code. Raises ModelError only if the model can't be reached at all."""
    rules_on = switch.enabled() if rules_on is None else rules_on
    out = AnalystResult(status="failed", task=task)
    earlier: list[Problem] = []

    for number in range(1, max_fixes + 2):
        if number == 1:
            messages, effort, step = first_messages(task), None, "analyst.write"
        else:
            last = out.attempts[-1]
            messages = fix_messages(task, last.number, last.code, last.reply,
                                    last.problem, earlier[:-1])
            effort, step = FIX_REASONING, f"analyst.fix{number - 1}"

        response = model("analyst", messages, reasoning_effort=effort,
                         run_id=run_id, step=step, profile=profile, log=log)
        code = extract_code(response.text)
        run, problem, sandbox_ms, checks = None, None, 0, []
        repeated = next((a for a in out.attempts if code and a.code == code), None)
        if code is None:
            problem = _no_code_problem(response.text, response.finish_reason)
        elif repeated is not None:
            # Same code, same failure: don't run it again, and say so plainly.
            problem = _repeat_problem(repeated)
        else:
            problem, checks = problem_before_run(code, rules_on=rules_on)
            if problem is None:   # only run code that passed the before-checks
                started = time.monotonic()
                run = run_code(code)
                sandbox_ms = int((time.monotonic() - started) * 1000)
                problem, after = problem_from_run(run, rules_on=rules_on)
                checks += after

        out.attempts.append(Attempt(
            number=number, reply=response.text, code=code, run=run, problem=problem,
            prompt_tokens_estimate=estimate_tokens(messages),
            input_tokens=response.input_tokens, output_tokens=response.output_tokens,
            cost_usd=response.cost_usd, model_ms=response.latency_ms, sandbox_ms=sandbox_ms,
            checks=checks,
        ))

        if problem is None:
            out.status = "ok"
            return out
        if problem.kind == "sandbox":
            # Our infrastructure failed, not the code: another attempt would only burn tokens.
            out.reason = f"sandbox failure: {problem.summary}"
            return out
        earlier.append(problem)

    out.reason = (f"no working code after {max_fixes} fixes; "
                  f"last problem ({out.attempts[-1].problem.kind}): {out.attempts[-1].problem.summary}")
    return out
