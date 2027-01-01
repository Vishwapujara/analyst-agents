"""Tracing (step 2.9, NFR-18): every run as an OpenTelemetry trace.

    run  (run_id, question, status, used tokens/calls/seconds, release, rules on/off)
    ├── classify   question tags, early exit
    ├── retrieve   tables, prompt modules chosen, its checks (events)
    ├── plan       rules or model, metric, filters, refusal
    │   └── model planner          tokens, cost, latency
    ├── analyze    status, fixes
    │   ├── model analyst
    │   ├── sandbox run            status, error
    │   └── ...                    one pair per attempt; every check is an event
    ├── review     verdict, cause, reason, its checks (events)
    │   └── model reviewer
    └── write      sentence by template/model/fallback, saved location

Off unless switched on: with no exporter the OpenTelemetry API is a no-op, so
tests, CI and evals pay nothing. To send traces to Jaeger (docker compose file
next to this one):

    docker compose -f observability/docker-compose.yml up -d     # UI: http://localhost:16686
    uv run python -m agents.pipeline --trace "What was total revenue in the UK in 2011?"

or set OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 for any command.

Why OpenTelemetry and not our own JSON log: the same spans go to Jaeger now and
to AWS X-Ray in Phase 5 by changing the exporter, not the code (design 0.5).
Model-call attributes use the OpenTelemetry GenAI names (gen_ai.*), so any
tool that knows them can show tokens per model.
"""

import os
import subprocess
from contextlib import contextmanager
from functools import cache
from typing import Callable, Iterable

from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode

SERVICE = "analyst-agents"
DEFAULT_ENDPOINT = "http://localhost:4318"
JAEGER_UI = "http://localhost:16686"

tracer = trace.get_tracer(SERVICE)


@cache
def release() -> str:
    """The code version a run used: the git commit, '+dirty' with uncommitted changes.
    In AWS there's no git: the image is built with RELEASE set to its tag (Phase 4)."""
    if os.environ.get("RELEASE"):
        return os.environ["RELEASE"]
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                             timeout=2).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=2).stdout.strip()
        return (sha or "unknown") + ("+dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def setup(endpoint: str | None = None, exporter=None) -> bool:
    """Send spans somewhere: to `exporter` (tests), or by OTLP over HTTP to
    `endpoint` / $OTEL_EXPORTER_OTLP_ENDPOINT (Jaeger). False: tracing stays off."""
    endpoint = endpoint or os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if exporter is None and not endpoint:
        return False
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor, SimpleSpanProcessor

    if exporter is None:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        processor = BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces"))
    else:
        processor = SimpleSpanProcessor(exporter)
    provider = TracerProvider(resource=Resource.create(
        {"service.name": SERVICE, "service.version": release()}))
    provider.add_span_processor(processor)
    trace.set_tracer_provider(provider)
    return True


_cloud = False


def _span_processor_base():
    from opentelemetry.sdk.trace import SpanProcessor
    return SpanProcessor


class Collector(_span_processor_base()):
    """Keeps each trace's finished spans in memory, so the orchestrator can work out
    where a run's time went (6.3) without reading them back from X-Ray.
    A SpanProcessor subclass: the SDK calls hooks a plain class doesn't have
    (found in dev: "'Collector' object has no attribute '_on_ending'")."""

    def __init__(self):
        self.spans: dict[str, list] = {}

    def on_start(self, span, parent_context=None):
        pass

    def on_end(self, span):
        tid = format(span.context.trace_id, "032x")
        self.spans.setdefault(tid, []).append(
            (span.name, (span.end_time - span.start_time) / 1e6, dict(span.attributes or {})))

    def pop(self, trace_id: str | None) -> list:
        return self.spans.pop(trace_id, []) if trace_id else []

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis=None):
        return True


collector = Collector()


class _SigV4:
    """requests auth: signs each OTLP export for X-Ray (service "xray") with the
    function's own role. The OpenTelemetry exporter doesn't sign by itself."""

    def __init__(self, region: str):
        import boto3
        self.session, self.region = boto3.Session(), region

    def __call__(self, r):
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest
        signed = AWSRequest(method=r.method, url=r.url, data=r.body,
                            headers={k: v for k, v in r.headers.items()
                                     if k.lower() in ("content-type", "x-aws-log-group", "x-aws-log-stream")})
        SigV4Auth(self.session.get_credentials().get_frozen_credentials(), "xray", self.region).add_auth(signed)
        r.headers.update(dict(signed.headers))
        return r


def setup_cloud() -> None:
    """Tracing in AWS (Phase 5 IDs, Phase 6 export). Every span goes to the collector
    (the run's time breakdown); with SPANS_LOG_GROUP set, spans are also exported to
    X-Ray's OTLP endpoint, which stores them in that CloudWatch log group (6.1).
    Without it, spans only give the run its trace ID (sent on as `traceparent`)."""
    global _cloud
    from opentelemetry.sdk.trace import TracerProvider
    if _cloud or isinstance(trace.get_tracer_provider(), TracerProvider):
        return
    from opentelemetry.sdk.resources import Resource
    provider = TracerProvider(resource=Resource.create(
        {"service.name": SERVICE, "service.version": release(),
         "deployment.environment": os.environ.get("ENV", "local")}))
    provider.add_span_processor(collector)
    if group := os.environ.get("SPANS_LOG_GROUP"):
        import requests
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        region = os.environ.get("AWS_REGION", "us-east-1")
        session = requests.Session()
        session.auth = _SigV4(region)
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(
            endpoint=f"https://xray.{region}.amazonaws.com/v1/traces", session=session,
            headers={"x-aws-log-group": group, "x-aws-log-stream": "spans"})))
    trace.set_tracer_provider(provider)
    _cloud = True


def breakdown(spans: list, queue_ms: float = 0.0) -> dict:
    """Where a run's time went (6.3), in ms and as shares of the whole: waiting in
    the queue, model inference, sandbox startup (round trip minus the code's own
    time: cold starts, data loading, the network), sandbox work, retrieval (catalog
    searches), rule checks (classify), and everything else (our own code)."""
    total = sum(d for name, d, _ in spans if name == "run")
    model = sum(d for name, d, _ in spans if name.startswith("model "))
    sandbox = sum(d for name, d, _ in spans if name == "sandbox run")
    work = sum(float(a.get("code_ms") or 0) for name, _, a in spans if name == "sandbox run")
    parts = {"queue": queue_ms, "model": model, "sandbox_startup": max(0.0, sandbox - work),
             "sandbox_work": work,
             "retrieval": sum(d for name, d, _ in spans if name == "retrieve"),
             "rule_checks": sum(d for name, d, _ in spans if name == "classify")}
    parts["other"] = max(0.0, total - sum(v for k, v in parts.items() if k != "queue"))
    whole = sum(parts.values()) or 1.0
    return {"ms": {k: round(v) for k, v in parts.items()},
            "share": {k: round(100 * v / whole, 1) for k, v in parts.items()}}


def carrier() -> dict:
    """The current trace context as headers ({'traceparent': ...}), for a call to another service."""
    from opentelemetry import propagate
    headers: dict = {}
    propagate.inject(headers)
    return headers


def flush() -> None:
    provider = trace.get_tracer_provider()
    if hasattr(provider, "force_flush"):
        provider.force_flush()


def trace_id(span: Span) -> str | None:
    ctx = span.get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


def trace_url(tid: str | None) -> str | None:
    return f"{JAEGER_UI}/trace/{tid}" if tid else None


def _clean(value):
    """Span attributes must be str, bool, int, float or a list of one of those."""
    if value is None:
        return None
    if isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, dict):
        return [f"{k}={v}" for k, v in value.items()]
    if isinstance(value, (list, tuple, set)):
        return [str(v) for v in value]
    return str(value)


def set_attrs(span: Span, **attrs) -> None:
    for k, v in attrs.items():
        if (v := _clean(v)) is not None:
            span.set_attribute(k.replace("__", "."), v)


def record_checks(span: Span, agent: str, checks: Iterable) -> None:
    """Every rule check as a span event: which ran, which passed, what failed."""
    failed = []
    for c in checks:
        span.add_event("check", {"agent": agent, "check.name": c.name, "check.passed": c.passed,
                                 **({"check.message": c.message} if c.message else {})})
        if not c.passed:
            failed.append(c.name)
    if failed:
        span.set_attribute(f"checks.failed.{agent}", failed)


@contextmanager
def stage(name: str, **attrs):
    with tracer.start_as_current_span(name) as span:
        set_attrs(span, stage=name, **attrs)
        yield span


def traced_model(model: Callable) -> Callable:
    """A span per model call, with tokens, cost and latency (GenAI names)."""
    def call(agent, messages, **kwargs):
        with tracer.start_as_current_span(f"model {agent}") as span:
            set_attrs(span, agent=agent, step=kwargs.get("step"), gen_ai__operation__name="chat")
            try:
                r = model(agent, messages, **kwargs)
            except Exception as e:
                span.record_exception(e)
                span.set_status(Status(StatusCode.ERROR, str(e)[:200]))
                raise
            set_attrs(span, gen_ai__system=r.provider, gen_ai__request__model=r.model,
                      gen_ai__usage__input_tokens=r.input_tokens,
                      gen_ai__usage__output_tokens=r.output_tokens,
                      cost_usd=r.cost_usd, latency_ms=r.latency_ms,
                      gen_ai__response__finish_reasons=[r.finish_reason or ""])
            return r
    return call


def traced_code(run_code: Callable) -> Callable:
    """A span per sandbox run: its status and error type."""
    def run(code, *args, **kwargs):
        with tracer.start_as_current_span("sandbox run") as span:
            set_attrs(span, code_lines=code.count("\n") + 1)
            r = run_code(code, *args, **kwargs)
            set_attrs(span, status=getattr(r, "status", None), error=getattr(r, "error_type", None),
                      code_ms=getattr(r, "duration_ms", None))   # the code's own time (6.3)
            if getattr(r, "status", "ok") != "ok":
                span.set_status(Status(StatusCode.ERROR, str(getattr(r, "error", ""))[:200]))
            return r
    return run
