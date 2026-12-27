"""Step 2.6: the Reviewer's rules (result against plan) and its exam file.

Each rule gets a result that should pass and one that should fail, built by
hand, so these run without data or a model (except the real-customer lookup).
"""

import pytest

from agents.planner import Plan
from agents.reviewer import Review, review_rules
from agents.reviewer.checks import (answer_present, filters_respected, groups_are_real,
                                    parts_add_up, top_n_rows)
from evals.reviewer_check import load_cases
from tests.markers import needs_data


def df(columns, rows):
    return {"type": "dataframe", "columns": columns, "rows": rows,
            "shape": [len(rows), len(columns)], "truncated": False, "infinite": False}


def js(value):
    return {"type": "json", "value": value}


def review(result, **plan):
    return Review("q", Plan("q", **plan), "", result)


NET = js({"net_revenue": 90.0, "gross_sales": 100.0, "returns_value": 10.0})


# --- answer_present ---------------------------------------------------------------

def test_answer_present_passes_when_the_answer_key_is_there():
    assert answer_present(review(NET, answer="net_revenue")) is None


def test_answer_present_names_the_missing_key():
    msg = answer_present(review(js({"revenue": 1.0}), answer="net_revenue"))
    assert "'net_revenue'" in msg and "revenue" in msg


def test_answer_present_skips_a_plain_number():
    assert answer_present(review({"type": "scalar", "value": 3}, answer="order_count")) is None


# --- top_n_rows --------------------------------------------------------------------

TOP2 = df(["country", "net_revenue"], [["EIRE", 9.0], ["Germany", 8.0]])


def test_top_n_passes_with_n_rows_highest_first():
    assert top_n_rows(review(TOP2, top_n=2, answer="net_revenue")) is None


def test_top_n_rejects_the_wrong_number_of_rows():
    assert "top 3" in top_n_rows(review(TOP2, top_n=3, answer="net_revenue"))


def test_top_n_rejects_lowest_first():
    low_first = df(["country", "net_revenue"], [["Germany", 8.0], ["EIRE", 9.0]])
    assert "highest first" in top_n_rows(review(low_first, top_n=2, answer="net_revenue"))


# --- parts_add_up ---------------------------------------------------------------

def test_parts_add_up_passes_when_net_is_gross_minus_returns():
    assert parts_add_up(review(NET)) is None


def test_parts_add_up_catches_gross_reported_as_net():
    msg = parts_add_up(review(js({"net_revenue": 100.0, "gross_sales": 100.0, "returns_value": 10.0})))
    assert "must subtract the returns" in msg


def test_parts_add_up_names_the_row_in_a_table():
    t = df(["month", "gross_sales", "returns_value", "net_revenue"],
           [["2011-01", 100.0, 10.0, 90.0], ["2011-02", 50.0, 5.0, 50.0]])
    assert "row 2" in parts_add_up(review(t))


def test_parts_add_up_accepts_gross_named_revenue():
    """q16's correct code kept the gross column as `revenue`."""
    t = df(["customer_id", "revenue", "returns_value", "net_revenue"], [[18102, 100.0, 10.0, 90.0]])
    assert parts_add_up(review(t)) is None


def test_parts_add_up_skips_results_without_the_three_parts():
    assert parts_add_up(review(js({"order_count": 5}))) is None


# --- groups_are_real -------------------------------------------------------------

def test_a_country_not_in_the_data_is_rejected():
    assert "'UK'" in groups_are_real(review(df(["country", "net_revenue"], [["UK", 1.0]])))


def test_real_countries_pass():
    assert groups_are_real(review(TOP2)) is None


def test_a_missing_customer_id_is_never_a_customer():
    t = df(["customer_id", "net_revenue"], [[None, 2575278.9]])
    assert "dropped" in groups_are_real(review(t))


@needs_data
@pytest.mark.parametrize("fake", [-1, "Unknown", 0])
def test_a_made_up_customer_id_is_rejected(fake):
    t = df(["customer_id", "net_revenue"], [[fake, 2575278.9]])
    assert "not a real customer" in groups_are_real(review(t))


@needs_data
def test_a_real_customer_passes():
    assert groups_are_real(review(df(["customer_id", "net_revenue"], [[18102, 1.0]]))) is None


# --- filters_respected -----------------------------------------------------------

def test_an_excluded_country_must_not_appear():
    t = df(["country", "net_revenue"], [["United Kingdom", 9.0]])
    msg = filters_respected(review(t, filters={"country": "not United Kingdom"}))
    assert "excludes 'United Kingdom'" in msg


def test_only_the_asked_country_may_appear():
    msg = filters_respected(review(TOP2, filters={"country": "EIRE"}))
    assert "'Germany'" in msg


def test_months_must_be_inside_the_period():
    t = df(["month", "net_revenue"], [["2010-12", 1.0], ["2011-01", 2.0]])
    msg = filters_respected(review(t, filters={"period": "2011-01-01 to 2011-12-09"}))
    assert "2010-12" in msg


def test_months_inside_the_period_pass():
    t = df(["month", "net_revenue"], [["2011-01", 1.0], ["2011-12", 2.0]])
    assert filters_respected(review(t, filters={"period": "2011-01-01 to 2011-12-09"})) is None


# --- the rules together and the switch ----------------------------------------------

def test_every_rule_runs_and_is_recorded():
    names = [r.name for r in review_rules(review(NET, answer="net_revenue"), rules_on=True)]
    assert names == ["answer_present", "group_columns_present", "top_n_rows", "parts_add_up", "groups_are_real",
                     "filters_respected"]


def test_rules_off_skips_the_reviewer_rules():
    assert review_rules(review(NET), rules_on=False) == []


# --- the exam file ---------------------------------------------------------------

def test_the_exam_has_good_and_bad_cases_with_a_cause():
    cases = load_cases()
    assert len({c["id"] for c in cases}) == len(cases)
    assert {c["expect"] for c in cases} == {"approve", "reject"}
    for c in cases:
        assert c["code"].strip() and c["plan"]
        if c["expect"] == "reject":
            assert c["cause"] in ("analysis", "plan"), c["id"]
        Plan(c["question"], **c["plan"])          # the plan fields are real Plan fields


# --- the agent: rules first, then the model (scripted, so free) ----------------------

from agents.reviewer import review as run_review                     # noqa: E402
from agents.reviewer.agent import system_prompt, tables_used, user_prompt   # noqa: E402
from tests.agents.test_model_planner import ScriptedModel            # noqa: E402

APPROVE = {"verdict": "approve", "cause": None, "reason": None}
REJECT = {"verdict": "reject", "cause": "analysis",
          "reason": "line 3 counts lines with count(), not distinct invoices: use nunique()"}
CODE = "sales = load_table('sales_lines')\nresult = {'order_count': sales['invoice'].count()}"


def good_review():
    return Review("How many orders were placed?", Plan("q", answer="order_count",
                  output="a dict with key order_count", steps=["order_count = distinct invoices"]),
                  CODE, js({"order_count": 36000}))


def test_a_failed_rule_rejects_without_a_model_call():
    model = ScriptedModel()
    v = run_review(review(js({"net_revenue": 100.0, "gross_sales": 100.0, "returns_value": 10.0})), model=model)
    assert (v.verdict, v.cause, v.source, v.calls) == ("reject", "analysis", "rules", 0)
    assert v.reason.startswith("parts_add_up:") and model.calls == []
    # the checks are kept for the trace, and are not mistaken for report notes (found in 2.9)
    assert v.notes == [] and "parts_add_up" in [c.name for c in v.checks if not c.passed]


def test_the_model_approves():
    model = ScriptedModel(APPROVE)
    v = run_review(good_review(), model=model)
    assert (v.verdict, v.cause, v.source, v.calls) == ("approve", None, "model", 1)
    assert model.calls[0]["agent"] == "reviewer"


def test_the_model_rejects_with_cause_and_reason():
    v = run_review(good_review(), model=ScriptedModel(REJECT))
    assert (v.verdict, v.cause) == ("reject", "analysis") and "nunique" in v.reason


@pytest.mark.parametrize("bad, problem", [
    ("I think it's fine", "not valid JSON"),
    ({"verdict": "maybe"}, "approve"),
    ({"verdict": "reject", "cause": "code", "reason": REJECT["reason"]}, 'cause "analysis"'),
    ({"verdict": "reject", "cause": "plan", "reason": "wrong"}, "specific reason"),
])
def test_an_unusable_verdict_gets_one_retry_with_the_reason(bad, problem):
    model = ScriptedModel(bad, APPROVE)
    v = run_review(good_review(), model=model)
    assert v.verdict == "approve" and v.calls == 2 and problem in v.problems[0]
    assert problem in model.calls[1]["messages"][-1]["content"]


def test_two_unusable_verdicts_fail_never_approve():
    v = run_review(good_review(), model=ScriptedModel("nope", "still nope"))
    assert v.verdict == "failed" and v.calls == 2 and "no valid verdict" in v.reason


def test_the_prompt_has_question_plan_code_result_and_the_passed_rules():
    r = good_review()
    u = user_prompt(r, ["answer_present", "top_n_rows"])
    for part in ["How many orders", "1. order_count = distinct invoices", "load_table('sales_lines')",
                 "36000", "answer_present, top_n_rows"]:
        assert part in u
    assert "Table sales_lines" in system_prompt(r) and "Approved definitions" in system_prompt(r)


def test_the_prompt_describes_the_tables_the_code_reads():
    r = Review("q", Plan("q", tables=["orders"]), "a = load_table('return_lines')", None)
    assert tables_used(r) == ["return_lines"]
    assert tables_used(Review("q", Plan("q", tables=["orders"]), "x = 1", None)) == ["orders"]


def test_a_table_must_name_its_groups_as_the_plan_did():
    # q05, Dec 27: rename(columns={'index': 'month'}) after reset_index() did nothing
    df = {"type": "dataframe", "columns": ["invoice_date", "net_revenue"], "rows": [["2011-01", 1.0]]}
    v = run_review(review(df, answer="net_revenue", group_columns=["month"]), model=ScriptedModel())
    assert (v.verdict, v.source) == ("reject", "rules") and v.reason.startswith("group_columns_present:")
    ok = {**df, "columns": ["month", "net_revenue"]}
    assert all(c.passed for c in review_rules(review(ok, answer="net_revenue", group_columns=["month"])))
