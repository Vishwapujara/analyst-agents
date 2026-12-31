"""The orchestrator's call to the sandbox function (Phase 5, step 5.2)."""

import io
import json

import pytest
from botocore.exceptions import ClientError

from mcp_servers.sandbox.runner import SandboxResult
from services import common
from services.orchestrator import handler as orch


class FakeLambda:
    def __init__(self, body=None, function_error=None, error_code=None):
        self.body, self.function_error, self.error_code, self.calls = body, function_error, error_code, []

    def invoke(self, FunctionName, Payload):
        self.calls.append((FunctionName, json.loads(Payload)))
        if self.error_code:
            raise ClientError({"Error": {"Code": self.error_code, "Message": "x"}}, "Invoke")
        out = {"Payload": io.BytesIO(json.dumps(self.body).encode())}
        return out | ({"FunctionError": self.function_error} if self.function_error else {})


@pytest.fixture
def fake(monkeypatch):
    def use(**kw):
        lam = FakeLambda(**kw)
        monkeypatch.setattr(common, "clients", lambda: {"lambda": lam})
        monkeypatch.setenv("SANDBOX_FUNCTION", "analyst-agents-dev-sandbox")
        return lam
    return use


def test_the_result_comes_back_as_a_sandbox_result(fake):
    lam = fake(body={"status": "ok", "kind": None, "stdout": "hi", "result": {"type": "number", "value": 2},
                     "isolation": "lambda+vpc+process", "cold": True, "data_ms": 900})
    r = orch.remote_run_code("result = 1 + 1", "r1")
    assert isinstance(r, SandboxResult) and r.status == "ok" and r.result["value"] == 2
    assert r.isolation == "lambda+vpc+process"
    assert lam.calls == [("analyst-agents-dev-sandbox", {"code": "result = 1 + 1", "run_id": "r1", "trace": {}})]


def test_a_failed_sandbox_function_is_a_sandbox_crash_not_a_bug(fake):
    fake(body={"errorType": "Runtime.ExitError", "errorMessage": "signal: killed"}, function_error="Unhandled")
    r = orch.remote_run_code("x = [0] * 10**10")
    assert (r.status, r.kind, r.error_type) == ("crashed", "sandbox", "Runtime.ExitError")


def test_a_throttled_sandbox_is_a_temporary_error(fake):
    fake(error_code="TooManyRequestsException")
    with pytest.raises(ClientError) as e:
        orch.remote_run_code("x = 1")
    assert orch.is_temporary(e.value)


def test_mcp_server_errors_that_may_pass_are_temporary():
    import urllib.error
    err = lambda code: urllib.error.HTTPError("https://x/mcp", code, "x", {}, None)  # noqa: E731
    assert orch.is_temporary(err(502)) and orch.is_temporary(err(429))
    assert not orch.is_temporary(err(403))              # not allowed: retrying won't help
    assert orch.is_temporary(TimeoutError())
