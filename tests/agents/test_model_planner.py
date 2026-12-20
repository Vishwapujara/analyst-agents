"""Step 2.5: the model Planner, with a scripted model (no provider, no tokens)."""

import json

import pytest

from agents.model_layer import ModelResponse
from agents.planner import make_plan, model_plan
from agents.planner.model_planner import check, parse, system_prompt, user_prompt
from agents.retriever import retrieve

ONE_ORDER = "How many customers have placed only one order?"

GOOD = {
    "answerable": True, "missing_data": None, "definitions": ["order", "customer"],
    "tables": ["sales_lines"],
    "steps": ["orders = number of distinct invoice per customer_id in sales_lines (drop missing customer_id)",
              "one_order_customers = number of customers with exactly 1 order"],
    "answer": "one_order_customers", "group_columns": [], "top_n": None,
    "output": "a dict with keys one_order_customers, customers",
}


def reply(obj, tokens=(2000, 300)) -> ModelResponse:
    text = obj if isinstance(obj, str) else f"```json\n{json.dumps(obj)}\n```"
    return ModelResponse(text=text, tool_calls=[], finish_reason="stop", input_tokens=tokens[0],
                         output_tokens=tokens[1], reasoning_tokens=0, cost_usd=0.0,
                         provider="fake", model="fake", latency_ms=1)


class ScriptedModel:
    def __init__(self, *replies):
        self.replies = [reply(r) for r in replies]
        self.calls = []

    def __call__(self, agent, messages, **kwargs):
        self.calls.append({"agent": agent, "messages": messages, **kwargs})
        return self.replies.pop(0)


def run(*replies, unsure=("condition",)):
    model = ScriptedModel(*replies)
    return model_plan(ONE_ORDER, list(unsure), retrieve(ONE_ORDER), model=model), model


# --- rules first --------------------------------------------------------------------

def test_a_confident_rule_plan_never_calls_the_model():
    model = ScriptedModel()
    p = make_plan("What was total revenue in the UK in 2011?", model=model)
    assert p.source == "rules" and model.calls == []


def test_an_unsure_rule_plan_goes_to_the_model():
    model = ScriptedModel(GOOD)
    p = make_plan(ONE_ORDER, model=model)
    assert p.source == "model" and p.unsure == ["condition"] and len(model.calls) == 1
    assert model.calls[0]["agent"] == "planner"


# --- a good reply -------------------------------------------------------------------

def test_a_good_plan_is_used_as_is():
    p, _ = run(GOOD)
    assert (p.answer, p.steps, p.tables, p.failed, p.refusal) == (
        "one_order_customers", GOOD["steps"], ["sales_lines"], None, None)
    assert (p.calls, p.input_tokens, p.output_tokens) == (1, 2000, 300)


def test_a_refusal_names_the_missing_data():
    p, _ = run({**GOOD, "answerable": False, "missing_data": "supplier costs", "steps": [], "tables": []})
    assert p.refusal == "supplier costs" and p.steps == []


def test_a_refusal_may_leave_the_plan_fields_null():
    p, _ = run({"answerable": False, "missing_data": "weather data", "definitions": None, "tables": None,
                "steps": None, "answer": None, "group_columns": None, "top_n": None, "output": None})
    assert p.refusal == "weather data" and p.calls == 1


# --- checks and the one retry --------------------------------------------------------

@pytest.mark.parametrize("bad, says", [
    ("I think we should count customers.", "not valid JSON"),
    ({k: v for k, v in GOOD.items() if k != "answer"}, "missing fields ['answer']"),
    ({**GOOD, "definitions": ["one_time_buyer"]}, "not approved definitions: ['one_time_buyer']"),
    ({**GOOD, "tables": ["customer_orders"]}, "tables that don't exist: ['customer_orders']"),
    ({**GOOD, "steps": []}, "steps must be a non-empty list"),
    ({**GOOD, "answer": "One Order Customers"}, "snake_case"),
    ({**GOOD, "output": "a number"}, "must mention the answer"),
    ({**GOOD, "answerable": False, "missing_data": ""}, "missing_data is empty"),
    # 2.5's first real run: a refusal with null fields; the type check hid the real problem
    ({"answerable": False, "missing_data": None, "definitions": [], "tables": [], "steps": [],
      "answer": None, "group_columns": [], "top_n": None, "output": None}, "missing_data is empty"),
    ({**GOOD, "top_n": "five"}, "top_n must be int"),
    ({**GOOD, "output": None}, "output must be a string"),
    # 2.5 with gpt-oss-120b: a list here crashed the check (.strip() on a list)
    ({**GOOD, "answerable": False, "missing_data": ["warehouse data"]}, "one string"),
])
def test_a_bad_reply_is_sent_back_once_with_the_reason(bad, says):
    p, model = run(bad, GOOD)
    assert p.failed is None and p.answer == "one_order_customers" and p.calls == 2
    assert says in p.problems[0]
    retry = model.calls[1]["messages"]
    assert retry[:2] == model.calls[0]["messages"]           # same prompt, not a new history
    assert says in retry[-1]["content"] and retry[-2]["role"] == "assistant"


def test_two_bad_replies_fail_with_the_reason():
    p, model = run({**GOOD, "tables": ["x"]}, {**GOOD, "tables": ["y"]})
    assert p.failed and "['y']" in p.failed and p.calls == 2 and p.steps == []


def test_parse_takes_the_last_json_block_or_a_bare_object():
    assert parse('```json\n{"a": 1}\n```\nthen\n```json\n{"a": 2}\n```') == {"a": 2}
    assert parse('Here you go: {"a": 3} done') == {"a": 3}
    assert "one JSON object" in parse("```json\n[1, 2]\n```")


def test_check_accepts_the_rule_planner_s_own_plans():
    """The examples in the prompt come from the rule planner: they must pass the same checks."""
    from agents.planner import plan, plan_json
    for q in ["What was total revenue in Germany in 2010?", "Which 3 products sold the most units?",
              "Which customer spent the most?", "What is our return rate?"]:
        assert check(plan_json(plan(q))) is None, q


# --- the prompt -----------------------------------------------------------------------

def test_prompt_says_why_the_rules_were_unsure():
    assert "condition on each customer" in user_prompt(ONE_ORDER, ["condition"])
    assert "relative date" in user_prompt("Revenue last year", ["relative_period"])


def test_prompt_lists_definitions_tables_and_rule_made_examples():
    s = system_prompt(retrieve(ONE_ORDER))
    assert "- retention = " in s and "Table sales_lines" in s
    assert "- orders: one row per invoice" in s                 # the other tables, one line each
    assert "Question: What was total revenue in Germany in 2010?" in s
    assert "net_revenue = gross_sales - returns_value" in s
    assert len(s) // 4 < 2500                                    # the estimate (docs/estimates.md)


def test_retriever_with_no_tables_gives_the_planner_every_table():
    from agents.retriever import Retrieval
    s = system_prompt(Retrieval("q"))
    assert all(f"Table {t}" in s for t in ["sales_lines", "orders", "products", "customers"])
