"""Where a run's time went (6.3): computed from the run's own spans."""

from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from observability import tracing


def test_the_breakdown_splits_sandbox_startup_from_work_and_adds_the_queue():
    spans = [("run", 10_000, {}), ("classify", 50, {}), ("retrieve", 450, {}),
             ("model planner", 2_000, {}), ("model analyst", 3_000, {}),
             ("sandbox run", 2_500, {"code_ms": 1_000}), ("write", 100, {})]
    b = tracing.breakdown(spans, queue_ms=2_000)
    assert b["ms"] == {"queue": 2000, "model": 5000, "sandbox_startup": 1500, "sandbox_work": 1000,
                       "retrieval": 450, "rule_checks": 50, "other": 2000}
    assert b["share"]["model"] == round(100 * 5000 / 12000, 1)
    assert round(sum(b["share"].values())) == 100


def test_the_collector_keeps_each_traces_spans_until_taken():
    provider = TracerProvider()
    collector = tracing.Collector()
    provider.add_span_processor(collector)
    t = provider.get_tracer("test")
    with t.start_as_current_span("run") as root:
        with t.start_as_current_span("sandbox run") as s:
            s.set_attribute("code_ms", 5)
    tid = format(root.get_span_context().trace_id, "032x")
    names = [n for n, _, _ in collector.pop(tid)]
    assert names == ["sandbox run", "run"] and collector.pop(tid) == []
    assert trace.get_tracer_provider() is not provider       # nothing global changed


def test_spans_to_xray_are_signed_with_the_functions_role(monkeypatch):
    import requests
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    r = requests.Request("POST", "https://xray.us-east-1.amazonaws.com/v1/traces", data=b"\x0a\x00",
                         headers={"Content-Type": "application/x-protobuf",
                                  "x-aws-log-group": "/analyst-agents/dev/spans"}).prepare()
    tracing._SigV4("us-east-1")(r)
    assert r.headers["Authorization"].startswith("AWS4-HMAC-SHA256")
    assert "/us-east-1/xray/aws4_request" in r.headers["Authorization"]
    assert "x-aws-log-group" in r.headers["Authorization"]          # the log group header is signed too
