"""complete(): send messages to the configured model, return a ModelResponse.

One client covers Ollama, Groq and OpenRouter because all three offer the
OpenAI-compatible chat API: only the URL, key and model name differ. Bedrock
(cloud phases) will be a second adapter behind the same function.

What this layer guarantees for every call:
  - provider and model come from config, never from the caller
  - temporary failures (rate limit, server error, timeout) are retried a few
    times with backoff; permanent ones (bad request, bad key) are not
  - one CallRecord is logged: tokens, cost, time, attempts, success or error
  - a request bigger than the model's tokens-per-minute limit is refused
    before it is sent
"""

import json
import random
import time
from dataclasses import dataclass, field

import httpx2
import openai

from agents.model_layer.calls import CallLog, CallRecord, call_log
from agents.model_layer.config import ModelSettings, resolve

_jitter = random.uniform   # tests replace it to make waits predictable (4.6)

# Tests and record/replay swap the network for something else (see replay.py).
TRANSPORT: httpx2.BaseTransport | None = None
_sleep = time.sleep  # replaced in tests so retries don't really wait


class ModelError(Exception):
    def __init__(self, message: str, retryable: bool, status: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class ModelResponse:
    text: str
    tool_calls: list[ToolCall]
    finish_reason: str | None
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    cost_usd: float
    provider: str
    model: str
    latency_ms: int
    raw: dict = field(repr=False, default_factory=dict)


def _client(s: ModelSettings) -> openai.OpenAI:
    http = httpx2.Client(transport=TRANSPORT) if TRANSPORT else None
    return openai.OpenAI(
        base_url=s.base_url, api_key=s.api_key, timeout=s.timeout_s,
        max_retries=0,  # we retry ourselves, so the behaviour is visible and tested
        http_client=http,
    )


def _request(s: ModelSettings, messages, tools, reasoning_effort, response_format) -> dict:
    req: dict = {"model": s.model, "messages": messages}
    if s.max_tokens:
        req["max_tokens"] = s.max_tokens
    if tools:
        req["tools"] = tools
    if response_format:
        req["response_format"] = response_format

    # reasoning_style is None when the model has no reasoning: then no effort
    # is sent, even if the caller asked for one.
    effort = reasoning_effort or s.reasoning_effort
    extra: dict = {}
    if effort and s.reasoning_style == "reasoning_effort":
        req["reasoning_effort"] = effort
    elif effort and s.reasoning_style == "openrouter":
        extra["reasoning"] = {"effort": effort}

    if s.provider == "openrouter":
        extra["provider"] = {"order": list(s.provider_order), "allow_fallbacks": False}
        extra["usage"] = {"include": True}   # ask OpenRouter to report the real cost
    if extra:
        req["extra_body"] = extra
    return req


def estimate_request_tokens(req: dict) -> int:
    """Rough size of a request as a rate limit counts it: input (~4 characters
    a token) plus the output it may produce (max_tokens)."""
    chars = sum(len(m.get("content") or "") for m in req["messages"])
    chars += len(json.dumps(req.get("tools") or []))
    return chars // 4 + int(req.get("max_tokens") or 0)


def _classify(e: Exception) -> ModelError:
    """Turn a client error into retryable / not retryable."""
    if isinstance(e, openai.APITimeoutError):
        return ModelError("timed out", retryable=True)
    if isinstance(e, openai.APIConnectionError):
        return ModelError(f"connection failed: {e}", retryable=True)
    if isinstance(e, openai.APIStatusError):
        retryable = e.status_code == 429 or e.status_code >= 500
        return ModelError(f"HTTP {e.status_code}: {e.message}", retryable, e.status_code)
    return ModelError(str(e), retryable=False)


def _fatal_cause(e: BaseException) -> BaseException | None:
    """The client wraps transport errors; find one marked `fatal` in the chain."""
    while e is not None:
        if getattr(e, "fatal", False):
            return e
        e = e.__cause__ or e.__context__
    return None


def _retry_after(e: Exception) -> float | None:
    response = getattr(e, "response", None)
    value = response.headers.get("retry-after") if response is not None else None
    try:
        return float(value) if value else None
    except ValueError:
        return None


def _parse(s: ModelSettings, data: dict, latency_ms: int) -> ModelResponse:
    choice = data["choices"][0]
    msg = choice.get("message") or {}
    calls = []
    for tc in msg.get("tool_calls") or []:
        args = tc["function"].get("arguments") or "{}"
        try:
            parsed = json.loads(args)
        except json.JSONDecodeError:
            parsed = {"_unparsed": args}  # the model sent bad JSON; the agent's checks decide
        calls.append(ToolCall(tc.get("id", ""), tc["function"]["name"], parsed))

    usage = data.get("usage") or {}
    in_tok = int(usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or 0)
    details = usage.get("completion_tokens_details") or {}
    reasoning = int(details.get("reasoning_tokens") or 0)

    if usage.get("cost") is not None:
        cost = float(usage["cost"])
    else:
        cost = (in_tok * s.price_input + out_tok * s.price_output) / 1_000_000

    return ModelResponse(
        text=msg.get("content") or "", tool_calls=calls,
        finish_reason=choice.get("finish_reason"),
        input_tokens=in_tok, output_tokens=out_tok, reasoning_tokens=reasoning,
        cost_usd=cost, provider=s.provider, model=s.model,
        latency_ms=latency_ms, raw=data,
    )


def complete(
    agent: str,
    messages: list[dict],
    *,
    tools: list[dict] | None = None,
    reasoning_effort: str | None = None,
    response_format: dict | None = None,
    run_id: str | None = None,
    step: str | None = None,
    profile: str | None = None,
    log: CallLog | None = None,
) -> ModelResponse:
    """Call the model configured for `agent`. Raises ModelError if it fails for good."""
    s = resolve(agent, profile)
    log = log or call_log
    req = _request(s, messages, tools, reasoning_effort, response_format)
    if s.tokens_per_minute and (size := estimate_request_tokens(req)) > s.tokens_per_minute:
        # The provider would refuse it (HTTP 413) or never fit it in a minute: fail now, clearly.
        raise ModelError(f"request too large for {s.provider}/{s.model}: ~{size} tokens "
                         f"(input + max_tokens) > {s.tokens_per_minute} tokens per minute",
                         retryable=False)
    max_attempts = int(s.retry.get("max_attempts", 3))
    base, cap = float(s.retry.get("base_delay_s", 2)), float(s.retry.get("max_delay_s", 30))

    start = time.monotonic()
    client = _client(s)
    error: ModelError | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            data = client.chat.completions.create(**req).model_dump()
            response = _parse(s, data, int((time.monotonic() - start) * 1000))
            log.add(CallRecord(
                agent=agent, provider=s.provider, model=s.model, profile=s.profile,
                run_id=run_id, step=step,
                input_tokens=response.input_tokens, output_tokens=response.output_tokens,
                reasoning_tokens=response.reasoning_tokens, cost_usd=response.cost_usd,
                cost_source="provider" if (data.get("usage") or {}).get("cost") is not None else "price_table",
                latency_ms=response.latency_ms, attempts=attempt, ok=True,
                finish_reason=response.finish_reason,
            ))
            return response
        except Exception as e:  # noqa: BLE001 - classified just below
            fatal = _fatal_cause(e)
            if fatal is not None:
                raise fatal from e  # e.g. a missing test recording: retrying can't help
            error = _classify(e)
            if not error.retryable or attempt == max_attempts:
                break
            delay = min(cap, base * 2 ** (attempt - 1))
            # Equal jitter (4.6): half the backoff, plus a random part of the other half,
            # so workers throttled together don't all retry at the same instant
            delay = delay / 2 + _jitter(0, delay / 2)
            _sleep(max(delay, min(cap, _retry_after(e) or 0)))

    log.add(CallRecord(
        agent=agent, provider=s.provider, model=s.model, profile=s.profile,
        run_id=run_id, step=step, input_tokens=0, output_tokens=0, reasoning_tokens=0,
        cost_usd=0.0, cost_source="none",
        latency_ms=int((time.monotonic() - start) * 1000), attempts=attempt,
        ok=False, error=str(error),
    ))
    raise error
