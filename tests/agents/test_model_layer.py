"""Step 2.0: the model layer. No real model is called: the network is faked."""

import copy
import json

import httpx2
import pytest

from agents.model_layer import CallLog, ConfigError, ModelError, client, complete, config, resolve
from agents.model_layer.replay import MissingRecording, RecordingTransport, recordings

REAL_CONFIG = config.load_config()
AGENTS = list(REAL_CONFIG["agents"])
MESSAGES = [{"role": "user", "content": "What was revenue in 2011?"}]


# --- helpers ------------------------------------------------------------------

def chat_json(content="ok", tool_calls=None, usage=None, finish="stop"):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "id": "c1", "object": "chat.completion", "created": 0, "model": "m",
        "choices": [{"index": 0, "message": message, "finish_reason": finish}],
        "usage": usage or {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    }


class FakeNetwork:
    """Returns the queued responses in order and remembers every request body."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.bodies = []

    def __call__(self, request):
        self.bodies.append(json.loads(request.content))
        status, body, headers = self.responses.pop(0)
        return httpx2.Response(status, json=body, headers=headers)


def ok(**kw):
    return (200, chat_json(**kw), {})


def err(status, headers=None):
    return (status, {"error": {"message": "nope"}}, headers or {})


@pytest.fixture
def net(monkeypatch):
    """Install a fake network; tests queue responses on it."""
    fake = FakeNetwork()
    monkeypatch.setattr(client, "TRANSPORT", httpx2.MockTransport(fake))
    monkeypatch.setattr(client, "_sleep", lambda s: fake.__dict__.setdefault("slept", []).append(s))
    monkeypatch.setattr(client, "_jitter", lambda lo, hi: hi)   # the longest wait: predictable
    monkeypatch.delenv("MODEL_PROFILE", raising=False)
    return fake


@pytest.fixture
def cfg(monkeypatch):
    """A copy of the real config that a test may change."""
    c = copy.deepcopy(REAL_CONFIG)
    c["providers"]["openrouter"]["provider_order"] = ["somehost"]
    monkeypatch.setattr(config, "load_config", lambda *a, **k: c)
    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-or-key")
    monkeypatch.delenv("MODEL_PROFILE", raising=False)
    return c


# --- config ---------------------------------------------------------------------

def test_default_profile_is_local_ollama(cfg):
    s = resolve("analyst")
    assert (s.profile, s.provider) == ("local", "ollama")
    assert s.max_tokens == 4000
    assert s.reasoning_effort is None  # qwen2.5-coder has no reasoning
    assert s.price_input == s.price_output == 0


def test_reasoning_model_gets_the_agents_effort(cfg):
    assert resolve("analyst", profile="fast").reasoning_effort == "medium"


def test_unlisted_model_is_refused(cfg):
    cfg["profiles"]["local"]["default"]["model"] = "mystery-model"
    with pytest.raises(ConfigError, match="not listed under 'models'"):
        resolve("analyst")


def test_profile_comes_from_environment(cfg, monkeypatch):
    monkeypatch.setenv("MODEL_PROFILE", "eval")
    s = resolve("planner")
    assert (s.provider, s.model) == ("openrouter", "openai/gpt-oss-120b")
    assert s.provider_order == ("somehost",)


def test_missing_api_key_names_the_variable(cfg, monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY")
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        resolve("writer", profile="fast")


def test_openrouter_must_be_pinned(cfg):
    cfg["providers"]["openrouter"]["provider_order"] = []
    with pytest.raises(ConfigError, match="pin"):
        resolve("analyst", profile="eval")


def test_agent_can_override_model_per_profile(cfg):
    cfg["models"]["ollama/bigger-model"] = {"input": 0, "output": 0, "reasoning": False}
    cfg["agents"]["analyst"]["profiles"] = {"local": {"model": "bigger-model"}}
    assert resolve("analyst").model == "bigger-model"
    assert resolve("planner").model != "bigger-model"


def test_unknown_agent_and_profile(cfg):
    with pytest.raises(ConfigError, match="unknown agent"):
        resolve("summariser")
    with pytest.raises(ConfigError, match="unknown profile"):
        resolve("analyst", profile="prod")


@pytest.mark.parametrize("profile", list(REAL_CONFIG["profiles"]))
@pytest.mark.parametrize("agent", AGENTS)
def test_every_agent_resolves_in_every_profile(cfg, agent, profile):
    s = resolve(agent, profile)
    assert s.model and s.base_url.startswith("http")


# --- requests and responses ----------------------------------------------------------

def test_request_and_response_ollama(net, cfg):
    net.responses.append(ok(content="£9.0M"))
    log = CallLog()
    r = complete("analyst", MESSAGES, run_id="r1", step="write_code", log=log)

    body = net.bodies[0]
    assert body["model"] == "qwen2.5-coder:7b"
    assert body["messages"] == MESSAGES
    assert body["max_tokens"] == 4000
    assert "reasoning_effort" not in body  # first real call failed with HTTP 400 when it was sent
    assert "provider" not in body

    assert r.text == "£9.0M" and (r.input_tokens, r.output_tokens) == (100, 20)
    rec = log.records[0]
    assert (rec.agent, rec.provider, rec.run_id, rec.step, rec.ok) == ("analyst", "ollama", "r1", "write_code", True)
    assert rec.cost_usd == 0 and rec.attempts == 1


def test_reasoning_effort_can_be_lowered_per_call(net, cfg):
    """The fix-the-error loop uses low effort (step 2.2)."""
    net.responses.append(ok())
    complete("analyst", MESSAGES, reasoning_effort="low", profile="fast", log=CallLog())
    assert net.bodies[0]["reasoning_effort"] == "low"


def test_request_over_the_tokens_per_minute_limit_is_refused_before_sending(net, cfg):
    """Step 2.2: Groq's free tier allows 8,000 tokens a minute; a bigger request gets HTTP 413."""
    assert resolve("analyst", "fast").tokens_per_minute == 8000
    big = [{"role": "user", "content": "x" * 4 * 5000}]   # ~5,000 tokens + max_tokens 4,000
    with pytest.raises(ModelError, match="too large") as e:
        complete("analyst", big, profile="fast", log=CallLog())
    assert not e.value.retryable and net.bodies == []   # nothing was sent
    net.responses.append(ok())
    complete("analyst", MESSAGES, profile="fast", log=CallLog())   # a normal one still goes
    assert len(net.bodies) == 1


def test_no_effort_sent_to_a_model_without_reasoning_even_if_asked(net, cfg):
    """Regression: qwen2.5-coder answered HTTP 400 'does not support thinking'."""
    net.responses.append(ok())
    complete("analyst", MESSAGES, reasoning_effort="low", log=CallLog())
    assert "reasoning_effort" not in net.bodies[0] and "reasoning" not in net.bodies[0]


def test_openrouter_request_pins_provider_and_uses_reported_cost(net, cfg):
    net.responses.append(ok(usage={"prompt_tokens": 1000, "completion_tokens": 500,
                                   "total_tokens": 1500, "cost": 0.000123}))
    log = CallLog()
    r = complete("planner", MESSAGES, profile="eval", log=log)
    body = net.bodies[0]
    assert body["provider"] == {"order": ["somehost"], "allow_fallbacks": False}
    assert body["reasoning"] == {"effort": "medium"} and "reasoning_effort" not in body
    assert body["usage"] == {"include": True}
    assert r.cost_usd == pytest.approx(0.000123)
    assert log.records[0].cost_source == "provider"


def test_cost_from_price_table_when_not_reported(net, cfg):
    cfg["models"]["groq/openai/gpt-oss-120b"].update(input=2.0, output=10.0)
    net.responses.append(ok(usage={"prompt_tokens": 1_000_000, "completion_tokens": 100_000,
                                   "total_tokens": 1_100_000}))
    log = CallLog()
    r = complete("writer", MESSAGES, profile="fast", log=log)
    assert r.cost_usd == pytest.approx(2.0 + 1.0)
    assert log.records[0].cost_source == "price_table"


def test_tool_calls_are_parsed(net, cfg):
    calls = [
        {"id": "t1", "type": "function", "function": {"name": "run_python", "arguments": '{"code": "1+1"}'}},
        {"id": "t2", "type": "function", "function": {"name": "run_python", "arguments": "{bad json"}},
    ]
    net.responses.append(ok(content=None, tool_calls=calls, finish="tool_calls"))
    r = complete("analyst", MESSAGES, tools=[{"type": "function", "function": {"name": "run_python"}}], log=CallLog())
    assert r.tool_calls[0].name == "run_python" and r.tool_calls[0].arguments == {"code": "1+1"}
    assert r.tool_calls[1].arguments == {"_unparsed": "{bad json"}  # left for the agent's checks
    assert r.finish_reason == "tool_calls"


# --- retries ------------------------------------------------------------------------

def test_rate_limit_is_retried_and_retry_after_is_respected(net, cfg):
    net.responses += [err(429, {"retry-after": "7"}), ok()]
    log = CallLog()
    complete("analyst", MESSAGES, log=log)
    assert len(net.bodies) == 2
    assert net.slept == [7.0]  # longer than the 2 s backoff, so it wins
    assert log.records[0].attempts == 2 and log.records[0].ok


def test_bad_request_is_not_retried(net, cfg):
    net.responses.append(err(400))
    log = CallLog()
    with pytest.raises(ModelError) as e:
        complete("analyst", MESSAGES, log=log)
    assert not e.value.retryable and e.value.status == 400
    assert len(net.bodies) == 1
    assert log.records[0].ok is False and "400" in log.records[0].error


def test_server_errors_give_up_after_max_attempts(net, cfg):
    net.responses += [err(503)] * 5
    log = CallLog()
    with pytest.raises(ModelError) as e:
        complete("analyst", MESSAGES, log=log)
    assert e.value.retryable
    assert len(net.bodies) == 5
    assert net.slept == [2.0, 4.0, 8.0, 16.0]  # exponential backoff, capped at 30 s
    assert log.records[0].attempts == 5 and not log.records[0].ok


# --- record and replay ------------------------------------------------------------------

def test_record_then_replay(tmp_path, cfg, monkeypatch):
    fake = FakeNetwork(ok(content="recorded answer"))
    monkeypatch.setattr(RecordingTransport, "__init__", _init_with_fake_network(fake))
    with recordings(tmp_path, mode="record"):
        first = complete("analyst", MESSAGES, log=CallLog())
    assert len(list(tmp_path.glob("*.json"))) == 1

    monkeypatch.undo()  # back to the real class: replay must not touch the network
    monkeypatch.setattr(config, "load_config", lambda *a, **k: cfg)
    with recordings(tmp_path):
        second = complete("analyst", MESSAGES, log=CallLog())
    assert first.text == second.text == "recorded answer"
    assert len(fake.bodies) == 1


def test_recording_never_contains_the_api_key(tmp_path, cfg, monkeypatch):
    fake = FakeNetwork(ok())
    monkeypatch.setattr(RecordingTransport, "__init__", _init_with_fake_network(fake))
    with recordings(tmp_path, mode="record"):
        complete("writer", MESSAGES, profile="fast", log=CallLog())
    saved = next(tmp_path.glob("*.json")).read_text()
    assert "test-groq-key" not in saved


def test_failed_responses_are_not_saved_as_recordings(tmp_path, cfg, monkeypatch):
    fake = FakeNetwork(err(400))
    monkeypatch.setattr(RecordingTransport, "__init__", _init_with_fake_network(fake))
    with recordings(tmp_path, mode="record"), pytest.raises(ModelError):
        complete("analyst", MESSAGES, log=CallLog())
    assert list(tmp_path.glob("*.json")) == []


def test_missing_recording_fails_fast_without_retries(tmp_path, cfg):
    log = CallLog()
    with recordings(tmp_path), pytest.raises(MissingRecording, match="Record it once"):
        complete("analyst", [{"role": "user", "content": "never recorded"}], log=log)


def _init_with_fake_network(fake):
    def init(self, directory, mode):
        self.directory, self.mode = directory, mode
        self.real = httpx2.MockTransport(fake)
    return init


# --- the call log ----------------------------------------------------------------------

def test_call_log_totals_per_run_and_file(tmp_path, net, cfg):
    net.responses += [ok(), ok()]
    log = CallLog(path=tmp_path / "calls.jsonl")
    complete("planner", MESSAGES, run_id="a", log=log)
    complete("writer", MESSAGES, run_id="b", log=log)
    assert log.totals("a") == {"calls": 1, "input_tokens": 100, "output_tokens": 20, "cost_usd": 0.0}
    assert log.totals()["calls"] == 2
    lines = (tmp_path / "calls.jsonl").read_text().splitlines()
    assert [json.loads(line)["agent"] for line in lines] == ["planner", "writer"]


# --- a real recorded response ------------------------------------------------------------

REAL_FIXTURES = config.ROOT / "tests" / "fixtures" / "llm"


def test_replay_of_a_real_ollama_response(cfg):
    """Recorded from qwen2.5-coder:7b on Dec 16, 2026 (the first real call).
    If the request changes (prompt, model, max_tokens), this fails with
    MissingRecording: record it again with mode='record'."""
    messages = [
        {"role": "system", "content": "You write pandas code. Reply with one Python code block only."},
        {"role": "user", "content": "A DataFrame `sales` has columns invoice_date (datetime) and revenue (float). "
                                    "Write code that prints total revenue for the year 2011."},
    ]
    log = CallLog()
    with recordings(REAL_FIXTURES):
        r = complete("analyst", messages, log=log)
    assert "dt.year == 2011" in r.text and "revenue" in r.text
    assert (r.input_tokens, r.output_tokens) == (58, 45)
    assert log.records[0].provider == "ollama" and log.records[0].ok


def test_retry_waits_are_jittered_between_half_and_the_full_backoff(net, cfg, monkeypatch):
    """Equal jitter (4.6): throttled workers don't all come back at the same instant."""
    monkeypatch.setattr(client, "_jitter", lambda lo, hi: lo)   # the shortest wait
    net.responses += [err(429), err(429), ok()]
    complete("analyst", MESSAGES, log=CallLog())
    assert net.slept == [1.0, 2.0]          # half of the 2 s and 4 s backoffs
