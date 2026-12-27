"""Step 2.9: each run is one trace, with a span per stage, model call and
sandbox run, and every rule check as an event. Spans go to an in-memory
exporter (no Jaeger, no Docker: runs on CI)."""

import pytest
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from agents.limits import RunLimits
from agents.pipeline import answer
from observability import tracing
from tests.agents.test_pipeline import APPROVE, CODE, UK, ScriptedModel, ran, sandbox

EXPORTER = InMemorySpanExporter()
_ON = tracing.setup(exporter=EXPORTER)   # a process can set its tracer provider once


@pytest.fixture(autouse=True)
def fresh():
    EXPORTER.clear()
    yield


def spans():
    return {s.name: s for s in EXPORTER.get_finished_spans()}


def run_uk(model=None, limits=None):
    return answer("What was total revenue in the UK in 2011?", model=model or ScriptedModel(CODE, APPROVE),
                  run_code=sandbox(ran(UK)), save=None, limits=limits)


def test_a_run_is_one_trace_with_a_span_per_stage():
    a = run_uk()
    got = EXPORTER.get_finished_spans()
    assert {s.context.trace_id for s in got} == {int(a.trace_id, 16)}       # one trace
    root = spans()["run"]
    stages = [s.name for s in got if s.parent and s.parent.span_id == root.context.span_id]
    assert stages == ["classify", "retrieve", "plan", "analyze", "review", "write"]
    assert root.attributes["run_id"] == a.run_id and root.attributes["status"] == "done"
    assert root.attributes["used.tokens"] == 2200 and root.attributes["rules"] == "on"


def test_model_calls_and_sandbox_runs_are_spans_under_their_stage():
    run_uk()
    s = spans()
    by_id = {x.context.span_id: x.name for x in EXPORTER.get_finished_spans()}
    assert by_id[s["model analyst"].parent.span_id] == "analyze"
    assert by_id[s["sandbox run"].parent.span_id] == "analyze"
    assert by_id[s["model reviewer"].parent.span_id] == "review"
    m = s["model analyst"].attributes
    assert (m["gen_ai.usage.input_tokens"], m["gen_ai.usage.output_tokens"], m["agent"]) == (1000, 100, "analyst")
    assert s["sandbox run"].attributes["status"] == "ok"


def test_the_trace_records_question_tags_prompt_modules_and_every_rule_check():
    run_uk()
    s = spans()
    assert "sales" in s["classify"].attributes["question.tags"]
    assert s["retrieve"].attributes["prompt.modules"]
    checks = [dict(e.attributes) for e in s["analyze"].events if e.name == "check"]
    assert {"columns_exist", "result_is_set"} <= {c["check.name"] for c in checks}
    assert all(c["check.passed"] for c in checks)
    reviewer = [e.attributes["check.name"] for e in s["review"].events if e.name == "check"]
    assert "answer_present" in reviewer
    assert s["review"].attributes["verdict"] == "approve" and s["plan"].attributes["source"] == "rules"


def test_a_failed_check_is_named_on_its_span():
    bad = {"net_revenue": 100.0, "gross_sales": 300.0, "returns_value": 50.0}   # parts don't add up
    answer("What was total revenue in the UK in 2011?", model=ScriptedModel(CODE, CODE, CODE),
           run_code=sandbox(ran(bad), ran(bad), ran(bad)), save=None)
    reviews = [x for x in EXPORTER.get_finished_spans() if x.name == "review"]
    assert reviews and "parts_add_up" in reviews[0].attributes["checks.failed.reviewer"]
    assert reviews[0].attributes["verdict"] == "reject"


def test_an_early_exit_is_a_short_trace():
    answer("What was our profit margin in 2011?", model=ScriptedModel(), run_code=sandbox(), save=None)
    s = spans()
    assert set(s) == {"run", "classify"} and s["classify"].attributes["early_exit"] == "profit"
    assert s["run"].attributes["status"] == "cant_answer"


def test_a_run_stopped_by_a_limit_is_marked_as_an_error():
    a = run_uk(limits=RunLimits(max_model_calls=1))
    root = spans()["run"]
    assert a.stopped_by == "model calls" and root.status.status_code == StatusCode.ERROR
    assert root.attributes["stopped_by"] == "model calls"
    assert "model reviewer" not in spans()                  # the refused call never started


def test_a_model_error_is_recorded_on_its_span():
    def broken(agent, messages, **kw):
        raise RuntimeError("provider down")
    with pytest.raises(RuntimeError):
        run_uk(model=broken)
    m = spans()["model analyst"]
    assert m.status.status_code == StatusCode.ERROR and m.events[0].name == "exception"


def test_tracing_is_off_unless_switched_on(monkeypatch):
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    assert tracing.setup() is False
    assert tracing.trace_url("ab" * 16) == "http://localhost:16686/trace/" + "ab" * 16
