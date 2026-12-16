"""The record of every model call: provider, model, tokens, cost, time.

Kept in memory per process, and appended to a JSON-lines file when a path is
set (e.g. runs/calls.jsonl). Tracing (step 2.9) will add the same fields to spans.
"""

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class CallRecord:
    agent: str
    provider: str
    model: str
    profile: str
    run_id: str | None
    step: str | None
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cost_usd: float
    cost_source: str          # "provider" (reported) or "price_table" (calculated)
    latency_ms: int
    attempts: int
    ok: bool
    error: str | None = None
    finish_reason: str | None = None
    at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class CallLog:
    def __init__(self, path: Path | None = None):
        self.records: list[CallRecord] = []
        self.path = path

    def add(self, record: CallRecord) -> None:
        self.records.append(record)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as f:
                f.write(json.dumps(asdict(record)) + "\n")

    def for_run(self, run_id: str) -> list[CallRecord]:
        return [r for r in self.records if r.run_id == run_id]

    def totals(self, run_id: str | None = None) -> dict:
        rs = self.for_run(run_id) if run_id else self.records
        return {
            "calls": len(rs),
            "input_tokens": sum(r.input_tokens for r in rs),
            "output_tokens": sum(r.output_tokens for r in rs),
            "cost_usd": round(sum(r.cost_usd for r in rs), 6),
        }

    def clear(self) -> None:
        self.records.clear()


call_log = CallLog()  # the default log every call goes to
