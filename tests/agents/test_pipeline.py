"""Step 2.5: answer() connects every agent. Scripted model and a fake sandbox:
no provider, no data, no keys (runs on CI)."""

import json

from agents.model_layer import ModelResponse
from agents.pipeline import answer
from evals.e2e_check import judge
from mcp_servers.sandbox.runner import SandboxResult


def reply(text: str) -> ModelResponse:
    return ModelResponse(text=text, tool_calls=[], finish_reason="stop", input_tokens=1000,
                         output_tokens=100, reasoning_tokens=0, cost_usd=0.0,
                         provider="fake", model="fake", latency_ms=1)


class ScriptedModel:
    def __init__(self, *replies: str):
        self.replies = list(replies)
        self.agents: list[str] = []

    def __call__(self, agent, messages, **kwargs):
        self.agents.append(agent)
        return reply(self.replies.pop(0))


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


CODE = "```python\nresult = {'net_revenue': 7590460.61, 'gross_sales': 1.0, 'returns_value': 1.0}\n```"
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
    model, run = ScriptedModel(CODE), sandbox(ran({"net_revenue": 7590460.61, "gross_sales": 1.0,
                                                   "returns_value": 1.0}))
    a = answer("What was total revenue in the UK in 2011?", model=model, run_code=run)
    assert a.status == "done" and a.plan.source == "rules" and model.agents == ["analyst"]
    assert a.result["value"]["net_revenue"] == 7590460.61
    assert a.assumptions and "2011-12-09" in a.assumptions[0]          # partial year, for the report
    assert [s.name for s in a.stages] == ["classify", "retrieve", "plan", "analyze"]
    assert "'United Kingdom'" in "\n".join(a.plan.steps)               # the adapter ran


def test_an_unsure_question_goes_to_the_model_planner_then_the_analyst():
    code = "```python\nresult = {'one_order_customers': 1618}\n```"
    model = ScriptedModel(f"```json\n{json.dumps(PLAN)}\n```", code)
    a = answer("How many customers have placed only one order?", model=model,
               run_code=sandbox(ran({"one_order_customers": 1618})))
    assert a.status == "done" and a.plan.source == "model" and model.agents == ["planner", "analyst"]
    assert a.model_calls == 2 and a.input_tokens == 2000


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
