"""The sandbox function (5.2): runs code with the runner's limits; reports cold starts."""

import pytest

from mcp_servers.sandbox import runner
from services.sandbox import handler as sb


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(sb, "load_data", lambda: None)
    monkeypatch.setitem(sb._state, "cold", True)


def test_runs_code_and_says_it_was_a_cold_start_only_once(local, monkeypatch):
    seen = []
    monkeypatch.setattr(runner, "run", lambda code, timeout_s, memory_mb: seen.append((timeout_s, memory_mb))
                        or runner.SandboxResult("ok", None, "", result={"type": "number", "value": 2}))
    first = sb.handler({"code": "result = 1 + 1", "run_id": "r1"})
    second = sb.handler({"code": "result = 1 + 1"})
    assert first["status"] == "ok" and first["result"]["value"] == 2
    assert (first["cold"], second["cold"]) == (True, False)
    assert first["isolation"].startswith("lambda+vpc+")


def test_callers_cannot_raise_the_limits(local, monkeypatch):
    seen = []
    monkeypatch.setattr(runner, "run", lambda code, timeout_s, memory_mb: seen.append((timeout_s, memory_mb))
                        or runner.SandboxResult("ok", None, ""))
    sb.handler({"code": "x", "timeout_s": 9999, "memory_mb": 99999})
    assert seen == [(60, 1024)]
