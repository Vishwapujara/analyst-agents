"""Run limits (step 2.8, NFR-12): every run has a hard end.

    budget = Budget(RunLimits())
    model = budget.guard_model(complete)      # every agent's model calls go through it
    run_code = budget.guard_code(runner.run)  # and every sandbox run

Before each model call the budget checks calls, tokens and time, and raises
LimitReached when one is used up; the pipeline turns that into a failed run
with the reason. Before each sandbox run it checks time only (code runs cost
no tokens, and the sandbox has its own 30 s limit).

Why wrap the callables instead of adding checks inside each agent: there is
one place every model call passes through, so no agent (or a future one) can
forget a check, and the agents stay unaware of limits.

What it can't do: stop a call already in progress. A model call that started
at 9 min 59 s finishes; the next one is refused. The provider's own timeout
(and the sandbox's 30 s) bound how far past the limit a run can go.
"""

import time
from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class RunLimits:
    """Defaults from design.md 0.3 and measurements (ADR-15)."""
    max_model_calls: int = 25     # a run with 2 send-backs, every retry used, still fits (~26 worst)
    max_tokens: int = 40_000      # input + output; a normal run ~4.5K, one with a send-back ~15K
    max_seconds: float = 600      # 10 minutes from the start of the run


class LimitReached(Exception):
    def __init__(self, limit: str, used: float, cap: float):
        self.limit, self.used, self.cap = limit, used, cap
        shown = (lambda x: f"{x:.0f} s") if limit == "time" else (lambda x: f"{x:,}")
        super().__init__(f"run limit reached: {limit} {shown(used)} of {shown(cap)}")


class Budget:
    def __init__(self, limits: RunLimits | None = None, clock: Callable[[], float] = time.monotonic):
        self.limits = limits or RunLimits()
        self.clock = clock
        self.started = clock()
        self.calls = 0
        self.tokens = 0
        self.code_runs = 0

    @property
    def seconds(self) -> float:
        return self.clock() - self.started

    def check_time(self) -> None:
        if self.seconds >= self.limits.max_seconds:
            raise LimitReached("time", self.seconds, self.limits.max_seconds)

    def check(self) -> None:
        L = self.limits
        if self.calls >= L.max_model_calls:
            raise LimitReached("model calls", self.calls, L.max_model_calls)
        if self.tokens >= L.max_tokens:
            raise LimitReached("tokens", self.tokens, L.max_tokens)
        self.check_time()

    def guard_model(self, model: Callable) -> Callable:
        def guarded(*args, **kwargs):
            self.check()
            self.calls += 1               # a failed call counts too: it was an attempt
            r = model(*args, **kwargs)
            self.tokens += (r.input_tokens or 0) + (r.output_tokens or 0)
            return r
        return guarded

    def guard_code(self, run_code: Callable, on_run: Callable[[int], None] | None = None) -> Callable:
        def guarded(*args, **kwargs):
            self.check_time()
            self.code_runs += 1
            if on_run:
                on_run(self.code_runs)
            return run_code(*args, **kwargs)
        return guarded

    def used(self) -> dict:
        return {"model_calls": self.calls, "tokens": self.tokens,
                "seconds": round(self.seconds, 1), "code_runs": self.code_runs}
