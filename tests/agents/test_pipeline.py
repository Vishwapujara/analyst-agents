"""Steps 2.5-2.6: answer() connects every agent, and the Reviewer's send-back
loop. Scripted model and a fake sandbox: no provider, no data, no keys (runs on CI)."""

import json
from functools import partial

import pytest

from agents.model_layer import ModelResponse
from agents.pipeline import answer as real_answer
from mcp_servers.storage import store
from evals.e2e_check import judge
from mcp_servers.sandbox.runner import SandboxResult


@pytest.fixture(autouse=True)
def answer(tmp_path, monkeypatch):
    """Every test saves its reports in a temporary folder, never in reports/."""
    saved = partial(store.save_report, root=tmp_path)
    globals()["answer"] = partial(real_answer, save=saved)
    yield
    globals()["answer"] = real_answer


def reply(text: str) -> ModelResponse:
    return ModelResponse(text=text, tool_calls=[], finish_reason="stop", input_tokens=1000,
                         output_tokens=100, reasoning_tokens=0, cost_usd=0.0,
                         provider="fake", model="fake", latency_ms=1)


class ScriptedModel:
    def __init__(self, *replies: str):
        self.replies = list(replies)
        self.agents: list[str] = []
        self.messages: list[list[dict]] = []

    def __call__(self, agent, messages, **kwargs):
        self.agents.append(agent)
        self.messages.append(messages)
        return reply(self.replies.pop(0))

    def last_user(self, i: int) -> str:
        return self.messages[i][-1]["content"]


def verdict(v: str, cause: str | None = None, reason: str | None = None, notes=()) -> str:
    return f"```json\n{json.dumps({'verdict': v, 'cause': cause, 'reason': reason, 'notes': list(notes)})}\n```"


APPROVE = verdict("approve")


def ran(value) -> SandboxResult:
    return SandboxResult("ok", None, stdout="", result={"type": "json", "value": value})


def sandbox(*results):
    queue = list(results)
    calls = []

    def run(code):
        calls.append(code)
        return queue.pop(0)
    run.calls = calls
    return run


UK = {"net_revenue": 7590460.61, "gross_sales": 7900000.0, "returns_value": 309539.39}
CODE = f"```python\nresult = {UK}\n```"
PLAN = {"answerable": True, "missing_data": None, "definitions": ["order", "customer"],
        "tables": ["sales_lines"], "steps": ["count customers with exactly 1 distinct invoice"],
        "answer": "one_order_customers", "group_columns": [], "top_n": None,
        "output": "a dict with key one_order_customers"}


def test_a_clearly_unanswerable_question_costs_no_model_call():
    model, run = ScriptedModel(), sandbox()
    a = answer("What was our profit margin in 2011?", model=model, run_code=run)
    assert (a.status, a.refusal_key, a.model_calls) == ("cant_answer", "profit", 0)
    assert model.agents == [] and run.calls == [] and [s.name for s in a.stages] == ["classify"]


def test_a_rule_planned_question_calls_only_the_analyst():
    model, run = ScriptedModel(CODE, APPROVE), sandbox(ran(UK))
    a = answer("What was total revenue in the UK in 2011?", model=model, run_code=run)
    assert a.status == "done" and a.plan.source == "rules" and model.agents == ["analyst", "reviewer"]
    assert a.result["value"]["net_revenue"] == 7590460.61
    assert a.assumptions and "2011-12-09" in a.assumptions[0]          # partial year, for the report
    assert [s.name for s in a.stages] == ["classify", "retrieve", "plan", "analyze", "review", "write"]
    assert a.writing.sentence_by == "template" and "£7,590,460.61" in a.report.sentence
    assert a.saved.files == ["report.md"] and a.saved.run_id == a.run_id
    assert "'United Kingdom'" in "\n".join(a.plan.steps)               # the adapter ran


def test_an_unsure_question_goes_to_the_model_planner_then_the_analyst():
    code = "```python\nresult = {'one_order_customers': 1618}\n```"
    model = ScriptedModel(f"```json\n{json.dumps(PLAN)}\n```", code, APPROVE,
                          "1,618 customers have placed only one order.")
    a = answer("How many customers have placed only one order?", model=model,
               run_code=sandbox(ran({"one_order_customers": 1618})))
    assert a.status == "done" and a.plan.source == "model"
    assert model.agents == ["planner", "analyst", "reviewer", "writer"]     # no template for a model plan
    assert a.model_calls == 4 and a.input_tokens == 4000
    assert a.writing.sentence_by == "model" and a.report.sentence.startswith("1,618")


def test_a_planner_refusal_ends_as_cant_answer_without_the_analyst():
    refuse = {**PLAN, "answerable": False, "missing_data": "supplier costs"}
    model, run = ScriptedModel(f"```json\n{json.dumps(refuse)}\n```"), sandbox()
    a = answer("How much did we earn after paying our suppliers?", model=model, run_code=run)
    assert (a.status, a.reason) == ("cant_answer", "The data has no supplier costs.")
    assert run.calls == [] and a.analysis is None


def test_no_valid_plan_ends_as_failed():
    model = ScriptedModel("not json", "still not json")
    a = answer("How many customers have placed only one order?", model=model, run_code=sandbox())
    assert a.status == "failed" and a.reason.startswith("no valid plan")


def test_analyst_failure_ends_as_failed_with_its_reason():
    model = ScriptedModel(*["no code here"] * 4)
    a = answer("What was total revenue in the UK in 2011?", model=model, run_code=sandbox())
    assert a.status == "failed" and a.analysis is not None and a.reason


# --- the Reviewer and the send-back loop (2.6) ----------------------------------------

UK_Q = "What was total revenue in the UK in 2011?"
WRONG_YEAR = "the code filters 2010 ('2010-01-01' to '2011-01-01') but the question asks for 2011"


def test_approved_notes_are_kept_for_the_report():
    model = ScriptedModel(CODE, verdict("approve", notes=["December 2011 is partial"]))
    a = answer(UK_Q, model=model, run_code=sandbox(ran(UK)))
    assert a.status == "done" and a.notes == ["December 2011 is partial"] and a.send_backs == 0


def test_an_analysis_reject_restarts_the_analyst_with_the_reason():
    model = ScriptedModel(CODE, verdict("reject", "analysis", WRONG_YEAR), CODE, APPROVE)
    a = answer(UK_Q, model=model, run_code=sandbox(ran(UK), ran(UK)))
    assert a.status == "done" and a.send_backs == 1
    assert model.agents == ["analyst", "reviewer", "analyst", "reviewer"]
    assert WRONG_YEAR in model.last_user(2)                # the fresh Analyst is told why
    assert len(model.messages[2]) == 2                     # fresh: system + task, no old attempts
    assert a.plan.source == "rules"                        # the plan was kept
    assert [s.name for s in a.stages][-5:] == ["analyze", "review", "analyze", "review", "write"]
    assert a.model_calls == 4 and a.input_tokens == 4000 and len(a.replaced) == 1


def test_a_failed_reviewer_rule_sends_back_without_a_reviewer_call():
    bad = {**UK, "net_revenue": UK["gross_sales"]}               # gross reported as net
    model = ScriptedModel(CODE, CODE, APPROVE)
    a = answer(UK_Q, model=model, run_code=sandbox(ran(bad), ran(UK)))
    assert a.status == "done" and a.send_backs == 1
    assert model.agents == ["analyst", "analyst", "reviewer"]
    assert a.reviews[0].source == "rules" and "parts_add_up" in model.last_user(1)


def test_a_plan_reject_goes_to_the_model_planner_with_the_reason():
    code = "```python\nresult = {'one_order_customers': 1618}\n```"
    model = ScriptedModel(CODE, verdict("reject", "plan", "the question asks for 2011 but the plan is 2010"),
                          f"```json\n{json.dumps(PLAN)}\n```", code, APPROVE, "1,618 customers.")
    a = answer(UK_Q, model=model, run_code=sandbox(ran(UK), ran({"one_order_customers": 1618})))
    assert a.status == "done" and a.send_backs == 1 and a.plan.source == "model"
    assert model.agents == ["analyst", "reviewer", "planner", "analyst", "reviewer", "writer"]
    prompt = model.last_user(2)
    assert "rejected the earlier plan because: the question asks for 2011" in prompt
    assert "United Kingdom" in prompt                      # the rejected plan's steps are shown
    assert "sent back" in a.stages[-4].detail


def test_a_plan_reject_can_end_as_cant_answer():
    """'Did rainy weather affect our sales?': the rules plan plain revenue; the
    Reviewer says the data has no weather; the model Planner then refuses."""
    refuse = {**PLAN, "answerable": False, "missing_data": "weather data"}
    model = ScriptedModel(CODE, verdict("reject", "plan", "the question is about weather, which the data has none of"),
                          f"```json\n{json.dumps(refuse)}\n```")
    a = answer("Did rainy weather affect our sales?", model=model, run_code=sandbox(ran(UK)))
    assert (a.status, a.reason) == ("cant_answer", "The data has no weather data.")
    assert a.analysis is None and a.result is None          # the old answer is not kept as the answer
    assert a.model_calls == 3


def test_two_send_backs_then_failed_never_an_unreviewed_answer():
    no = verdict("reject", "analysis", WRONG_YEAR)
    model = ScriptedModel(CODE, no, CODE, no, CODE, no)
    a = answer(UK_Q, model=model, run_code=sandbox(ran(UK), ran(UK), ran(UK)))
    assert a.status == "failed" and a.send_backs == 2
    assert a.reason.startswith("still rejected after 2 send-backs (analysis)")
    assert model.agents == ["analyst", "reviewer"] * 3 and a.model_calls == 6


def test_plan_and_analysis_send_backs_share_the_limit():
    model = ScriptedModel(CODE, verdict("reject", "analysis", WRONG_YEAR),
                          CODE, verdict("reject", "plan", "the plan should be gross sales, not net"),
                          f"```json\n{json.dumps(PLAN)}\n```",
                          "```python\nresult = {'one_order_customers': 1618}\n```",
                          verdict("reject", "analysis", "counts lines, not distinct invoices per customer"))
    a = answer(UK_Q, model=model, run_code=sandbox(ran(UK), ran(UK), ran({"one_order_customers": 1618})))
    assert a.status == "failed" and a.send_backs == 2 and "lines, not distinct" in a.reason


def test_no_valid_verdict_fails():
    model = ScriptedModel(CODE, "looks fine to me", "yes, fine")
    a = answer(UK_Q, model=model, run_code=sandbox(ran(UK)))
    assert a.status == "failed" and a.reason.startswith("the Reviewer gave no valid verdict")


# --- judging ---------------------------------------------------------------------

def test_judge_refusals_and_false_refusals():
    model = ScriptedModel()
    a = answer("What was our profit margin in 2011?", model=model, run_code=sandbox())
    assert judge({"kind": "refusal", "reason": "profit"}, a, {})[0]
    assert not judge({"kind": "refusal", "reason": "marketing"}, a, {})[0]      # wrong reason
    ok, detail = judge({"kind": "number"}, a, {})
    assert not ok and "REFUSED an answerable question" in detail


def test_counts_are_scored_exactly():
    """3,814 for 3,815 passed until 2.5 (every number got 0.5%)."""
    from evals.analyst_check import score
    gold = {"value": 3815.0}
    result = {"type": "json", "value": {"products": 3814}}
    assert score(result, {"kind": "number", "key": "products"}, gold)[0]
    assert not score(result, {"kind": "number", "key": "products", "tolerance": 0}, gold)[0]


# --- rules off (2.10): the comparison run ---------------------------------------------

def test_with_rules_off_there_is_no_early_exit_and_the_model_planner_decides(monkeypatch):
    monkeypatch.setenv("RULES", "off")
    refuse = {**PLAN, "answerable": False, "missing_data": "cost or profit data"}
    model = ScriptedModel(f"```json\n{json.dumps(refuse)}\n```")
    a = answer("What was our profit margin in 2011?", model=model, run_code=sandbox())
    assert a.status == "cant_answer" and a.refusal_key is None and model.agents == ["planner"]
    assert "rules off" in a.stages[0].detail


def test_with_rules_off_even_a_question_the_rules_can_plan_goes_to_the_model(monkeypatch):
    monkeypatch.setenv("RULES", "off")
    plan = {**PLAN, "answer": "net_revenue", "steps": ["sum net revenue for the UK in 2011"],
            "output": "a dict with key net_revenue"}
    model = ScriptedModel(f"```json\n{json.dumps(plan)}\n```", CODE, APPROVE, "Revenue was £7,590,460.61.")
    a = answer("What was total revenue in the UK in 2011?", model=model, run_code=sandbox(ran(UK)))
    assert a.plan.source == "model" and a.plan.unsure == ["rules_off"]
    assert model.agents == ["planner", "analyst", "reviewer", "writer"]


# --- Checkpoints (4.6c) --------------------------------------------------------------

def test_checkpoints_are_saved_after_the_plan_and_after_approval():
    saved = []
    a = answer(UK_Q, model=ScriptedModel(CODE, APPROVE), run_code=sandbox(ran(UK)),
               on_checkpoint=lambda name, data: saved.append((name, json.loads(json.dumps(data)))))
    assert a.status == "done" and [n for n, _ in saved] == ["plan", "approved"]
    approved = saved[1][1]
    assert approved["result"]["value"]["net_revenue"] == 7590460.61 and "result =" in approved["code"]


def test_resuming_after_approval_calls_only_the_writer():
    saved = {}
    first = answer(UK_Q, model=ScriptedModel(CODE, APPROVE), run_code=sandbox(ran(UK)),
                   on_checkpoint=lambda name, data: saved.update({name: json.loads(json.dumps(data))}))
    model, run = ScriptedModel(), sandbox()          # any model or sandbox call would fail the test
    again = answer(UK_Q, model=model, run_code=run, checkpoint={"name": "approved", "data": saved["approved"]})
    assert again.status == "done" and again.resumed_from == "approved"
    assert model.agents == [] and run.calls == []
    assert again.report.sentence == first.report.sentence


def test_resuming_from_a_plan_skips_the_planner():
    saved = {}
    model = ScriptedModel(f"```json\n{json.dumps(PLAN)}\n```", "```python\nresult = {'one_order_customers': 1618}\n```",
                          APPROVE, "1,618 customers have placed only one order.")
    answer("How many customers have placed only one order?", model=model,
           run_code=sandbox(ran({"one_order_customers": 1618})),
           on_checkpoint=lambda name, data: saved.update({name: json.loads(json.dumps(data))}))
    model2 = ScriptedModel("```python\nresult = {'one_order_customers': 1618}\n```", APPROVE,
                           "1,618 customers have placed only one order.")
    again = answer("How many customers have placed only one order?", model=model2,
                   run_code=sandbox(ran({"one_order_customers": 1618})),
                   checkpoint={"name": "plan", "data": saved["plan"]})
    assert again.status == "done" and again.resumed_from == "plan"
    assert "planner" not in model2.agents and model2.agents[0] == "analyst"
