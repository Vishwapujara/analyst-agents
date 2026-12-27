"""Step 2.8: run limits and status updates. NFR-12 asks for "tests that force
each limit": each one here is forced with a scripted model, a fake sandbox or a
fake clock. No provider, no data, no keys (runs on CI)."""

import pytest

from agents.limits import Budget, LimitReached, RunLimits
from tests.agents.test_pipeline import APPROVE, CODE, UK, ScriptedModel, ran, reply, sandbox, verdict

UK_Q = "What was total revenue in the UK in 2011?"
REJECT = verdict("reject", "analysis", "the returns were not subtracted from gross sales")


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


# --- the Budget on its own ---------------------------------------------------------

def test_the_defaults_are_the_designed_limits():
    assert RunLimits() == RunLimits(max_model_calls=25, max_tokens=40_000, max_seconds=600)


def test_the_call_after_the_last_allowed_one_is_refused():
    b = Budget(RunLimits(max_model_calls=2))
    model = b.guard_model(lambda *a, **k: reply("x"))
    model("analyst", []), model("reviewer", [])
    with pytest.raises(LimitReached) as e:
        model("analyst", [])
    assert e.value.limit == "model calls" and str(e.value) == "run limit reached: model calls 2 of 2"


def test_tokens_are_counted_after_each_call_and_the_next_call_is_refused():
    b = Budget(RunLimits(max_tokens=1500))           # each reply is 1,000 in + 100 out
    model = b.guard_model(lambda *a, **k: reply("x"))
    model("a", [])
    model("a", [])                                    # 1,100 < 1,500: still allowed
    with pytest.raises(LimitReached, match="tokens 2,200 of 1,500"):
        model("a", [])


def test_a_failed_model_call_still_counts_as_a_call():
    b = Budget(RunLimits(max_model_calls=1))

    def broken(*a, **k):
        raise RuntimeError("provider down")
    with pytest.raises(RuntimeError):
        b.guard_model(broken)("a", [])
    assert b.calls == 1 and b.tokens == 0


def test_time_is_checked_before_model_calls_and_code_runs():
    clock = Clock()
    b = Budget(RunLimits(max_seconds=600), clock=clock)
    run = b.guard_code(lambda code: "ran")
    assert run("x") == "ran"
    clock.now = 600
    with pytest.raises(LimitReached, match="time 600 s of 600 s"):
        run("x")
    with pytest.raises(LimitReached):
        b.guard_model(lambda *a, **k: reply("x"))("a", [])


# --- limits inside a real run ------------------------------------------------------

def test_a_call_limit_stops_a_send_back_loop_and_never_returns_an_unreviewed_answer():
    model = ScriptedModel(CODE, REJECT, CODE, APPROVE)  # the approve is never reached
    a = answer_with(model, sandbox(ran(UK), ran(UK)), RunLimits(max_model_calls=3))
    assert (a.status, a.stopped_by) == ("failed", "model calls")
    assert a.reason == "run limit reached: model calls 3 of 3"
    assert model.agents == ["analyst", "reviewer", "analyst"] and a.report is None and a.saved is None
    assert a.stages[-1].detail == "stopped: run limit reached: model calls 3 of 3"
    assert a.used["model_calls"] == 3


def test_a_token_limit_stops_the_run_before_the_review():
    model = ScriptedModel(CODE, APPROVE)
    a = answer_with(model, sandbox(ran(UK)), RunLimits(max_tokens=1000))
    assert (a.status, a.stopped_by) == ("failed", "tokens") and model.agents == ["analyst"]
    assert a.report is None


def test_a_time_limit_stops_the_run_between_stages():
    clock = Clock()

    def slow_sandbox(code):
        clock.now += 700                               # the code run takes past 10 minutes
        return ran(UK)
    model = ScriptedModel(CODE, APPROVE)
    a = answer_with(model, slow_sandbox, RunLimits(), clock=clock)
    assert (a.status, a.stopped_by) == ("failed", "time") and model.agents == ["analyst"]
    assert a.reason == "run limit reached: time 700 s of 600 s"


def test_a_normal_run_is_far_inside_the_limits():
    a = answer_with(ScriptedModel(CODE, APPROVE), sandbox(ran(UK)), RunLimits())
    assert a.status == "done" and a.stopped_by is None
    assert a.used == {"model_calls": 2, "tokens": 2200, "seconds": a.used["seconds"], "code_runs": 1}


# --- status updates ------------------------------------------------------------------

def test_status_updates_say_what_the_run_is_doing_in_order():
    seen = []
    a = answer_with(ScriptedModel(CODE, APPROVE), sandbox(ran(UK)), RunLimits(), on_status=seen.append)
    assert seen == a.updates
    assert [(u.stage, u.message) for u in seen][:-1] == [
        ("classify", "checking the question"),
        ("retrieve", "finding the tables and data rules"),
        ("plan", "planning"),
        ("analyze", "writing the code"),
        ("analyze", "running the code (run 1)"),
        ("review", "reviewing the answer"),
        ("write", "writing the report"),
    ]
    assert seen[-1].stage == "done" and seen[-1].message.startswith("done in ")


def test_a_send_back_and_a_limit_show_up_in_the_status_updates():
    seen = []
    model = ScriptedModel(CODE, REJECT, CODE, APPROVE)
    answer_with(model, sandbox(ran(UK), ran(UK)), RunLimits(max_model_calls=3), on_status=seen.append)
    messages = [u.message for u in seen]
    assert "sent back to the Analyst (1 of 2): the returns were not subtracted from gross sales" in messages
    assert "writing the code again: the Reviewer sent it back" in messages
    assert seen[-1].stage == "failed" and seen[-1].message == "run limit reached: model calls 3 of 3"


def test_an_early_exit_still_ends_with_a_status_update():
    seen = []
    answer_with(ScriptedModel(), sandbox(), RunLimits(), question="What was our profit margin in 2011?",
                on_status=seen.append)
    assert [u.stage for u in seen] == ["classify", "cant_answer"]


def answer_with(model, run_code, limits, question=UK_Q, **kwargs):
    from agents.pipeline import answer
    return answer(question, model=model, run_code=run_code, limits=limits, save=None, **kwargs)
