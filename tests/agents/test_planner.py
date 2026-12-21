"""Step 2.5: the rule-based planner (a semantic layer, no model)."""

import pytest
import yaml

from agents.planner import plan
from agents.planner.rules_planner import find_country, find_group, find_periods, find_top_n
from data import dictionary
from evals.analyst_check import load_tasks, with_rules_plan
from evals.gold import load_questions
from evals.retriever_check import TRICKY

QUESTIONS = {q["id"]: q for q in load_questions()}
ANSWERABLE = [q for q in QUESTIONS.values() if q["kind"] != "refusal"]


# --- the plans for the eval questions ------------------------------------------------

@pytest.mark.parametrize("q", ANSWERABLE, ids=[q["id"] for q in ANSWERABLE])
def test_a_confident_plan_uses_the_approved_definition(q):
    """Never a confident wrong metric; unsure is allowed."""
    p = plan(q["question"])
    if not p.unsure:
        assert p.metric in q["definition"] or (p.metric == "revenue" and "customer_spend" in q["definition"])


def test_most_eval_questions_get_a_plan():
    unsure = [q["id"] for q in ANSWERABLE if plan(q["question"]).unsure]
    assert len(unsure) <= 3, unsure   # q11 q15 q20 (q22 got a recipe in 2.5)


@pytest.mark.parametrize("qid, metric, group, top_n, filters", [
    ("q01", "revenue", None, None, {}),
    ("q03", "revenue", None, None, {"country": "United Kingdom", "period": "2011-01-01 to 2011-12-09"}),
    ("q18", "customer", None, None, {"period": "2011-01-01 to 2011-12-09"}),   # "from us" is not the USA
    ("q04", "revenue", "month", 1, {}),
    ("q07", "revenue", "country", 1, {"country": "not United Kingdom"}),
    ("q09", "revenue", "product", 5, {}),
    ("q12", "average_order_value", None, None, {}),
    ("q16", "revenue", "customer", 1, {}),
    ("q17", "revenue", "customer", 10, {}),
    ("q21", "retention", None, None, {"years": "2010 and 2011"}),
    ("q24", "returned_units", "product", 1, {}),
    ("q26", "gross_sales", None, None, {"period": "2011-01-01 to 2011-12-09"}),
])
def test_plan_parts(qid, metric, group, top_n, filters):
    p = plan(QUESTIONS[qid]["question"])
    assert (p.metric, p.group, p.top_n, p.filters, p.unsure) == (metric, group, top_n, filters, [])


# --- what the steps say (the reason plans beat no plan) --------------------------------

def test_revenue_steps_subtract_returns_with_the_same_filters():
    steps = plan(QUESTIONS["q03"]["question"]).steps
    where = "(only rows where country is 'United Kingdom' and invoice_date >= '2011-01-01' and invoice_date < '2011-12-10')"
    assert where in steps[0] and where in steps[1] and steps[2] == "net_revenue = gross_sales - returns_value"


def test_gross_sales_does_not_subtract_returns():
    p = plan(QUESTIONS["q26"]["question"])
    assert p.answer == "gross_sales" and "return_lines" not in " ".join(p.steps)


def test_retention_is_an_intersection():
    steps = " ".join(plan(QUESTIONS["q21"]["question"]).steps)
    assert "intersection" in steps and "2010" in steps and "2011" in steps


def test_new_customers_are_found_over_all_the_data_before_the_period_filter():
    """q22's trap: filtering to 2011 first makes every 2010 buyer 'new' (739 vs 72)."""
    p = plan(QUESTIONS["q22"]["question"])
    assert (p.metric, p.group, p.unsure) == ("new_customer", "month", [])
    assert "over ALL the data" in p.steps[0] and "2011-01-01" not in p.steps[0]
    assert p.steps[1] == "keep only the customers (only rows where first_purchase >= '2011-01-01' and first_purchase < '2011-12-10')"
    # grouped by the month of first_purchase, never invoice_date: a plan that said
    # both made the Analyst group the wrong date (2.5)
    assert "per calendar month of first_purchase" in p.steps[2] and "invoice_date" not in " ".join(p.steps[1:])


def test_a_monthly_table_is_in_time_order_not_ranked():
    p = plan("Show monthly revenue for 2011.")
    assert p.steps[-1] == "sort by month" and "sorted by month" in p.output
    assert plan(QUESTIONS["q04"]["question"]).steps[-1] == "sort by net_revenue, highest first, keep the top 1"


def test_share_computes_the_metric_twice_then_a_percentage():
    p = plan(QUESTIONS["q19"]["question"])
    assert p.answer == "share_pct" and p.filters["segment"] == "customer_id is missing"
    assert sum("net_revenue = gross_sales - returns_value" in s for s in p.steps) == 2


def test_customer_rankings_drop_missing_ids_once():
    p = plan(QUESTIONS["q16"]["question"])
    assert p.steps[0].startswith("drop rows with a missing customer_id")
    assert sum("missing customer_id" in s for s in p.steps) == 1
    assert "customer_spend" in p.definitions


def test_grouped_plans_fill_gaps_and_rank():
    p = plan(QUESTIONS["q09"]["question"])
    assert any("filling missing values with 0" in s for s in p.steps)
    assert p.steps[-1] == "sort by net_revenue, highest first, keep the top 5"
    assert p.group_columns == ["stock_code", "description"]


def test_adapter_changes_and_partial_periods_are_recorded():
    p = plan(QUESTIONS["q03"]["question"])
    assert ("country", "UK", "United Kingdom") in [(c.field, c.before, c.after) for c in p.changes]
    assert p.assumptions and "2011-12-09" in p.assumptions[0]


# --- the pieces -----------------------------------------------------------------------

@pytest.mark.parametrize("question, group", [
    ("Which month had the highest revenue?", "month"), ("Show monthly revenue for 2011.", "month"),
    ("Which day of the week brings in the most revenue?", "day_of_week"),
    ("Who are our top 10 customers by revenue?", "customer"),
    ("What share of revenue comes from purchases with no customer ID?", None),
    ("What percentage of customers who bought in 2010 bought again in 2011?", None),
    ("How many customers bought from us in 2011?", None),
])
def test_find_group(question, group):
    assert find_group(question) == group


@pytest.mark.parametrize("question, group, n", [
    ("What were the top 5 products by revenue?", "product", 5),
    ("Which 5 products cost the most to buy?", "product", 5),
    ("Which country brought in the most revenue?", "country", 1),
    ("Show monthly revenue for 2011.", "month", None),
    ("Revenue by month", "month", None),
])
def test_find_top_n(question, group, n):
    assert find_top_n(question, group) == n


@pytest.mark.parametrize("question, found", [
    ("Revenue in the UK", ("UK", "United Kingdom", False)),
    ("Which country outside the United Kingdom sells most?", ("United Kingdom", "United Kingdom", True)),
    ("Revenue from Ireland", ("Ireland", "EIRE", False)),
    ("Sales in Germany excluding returns", ("Germany", "Germany", False)),
    ("Total revenue", None),
    ("How many customers bought from us in 2011?", None),            # q18: not the USA
    ("Revenue from the US", ("US", "USA", False)),
    ("What did UK customers spend?", ("UK", "United Kingdom", False)),
])
def test_find_country(question, found):
    assert find_country(question) == found


def test_date_ranges_are_half_open_so_the_last_day_is_whole():
    """'<= 2011-12-09' is midnight: the rest of 9 Dec was lost (q11, q22 in the first e2e run)."""
    steps = " ".join(plan("What was total revenue in December 2011?").steps)
    assert "invoice_date < '2011-12-10'" in steps and "<= " not in steps


def test_find_periods():
    assert find_periods("revenue in December 2011 vs 2010") == ["December 2011", "2010"]


# --- unsure: flagged, never guessed ----------------------------------------------------

@pytest.mark.parametrize("question, reason", [
    ("How did we do with the stuff people sent back?", "no_metric"),
    ("How many customers have placed only one order?", "condition"),   # q20: would count ALL customers
    ("What was turnover last year?", "relative_period"),               # t06: would sum ALL the data
    ("Revenue in 2010 and 2011", "several_periods"),
    ("What is our retention?", "needs_two_years"),
    ("What is the return rate per country?", "group_not_supported"),
])
def test_unsure_reasons(question, reason):
    assert reason in plan(question).unsure


def test_tricky_phrasings_are_mostly_flagged_not_guessed():
    """Wrong but sure on the tricky set: only t17 (weather) when written."""
    wrong_sure = []
    for q in yaml.safe_load(TRICKY.read_text())["questions"]:
        p = plan(q["question"])
        if not p.unsure and (q.get("not_in_data") or q["id"] in ("t06",)):
            wrong_sure.append(q["id"])
    assert wrong_sure == ["t17"]


# --- the semantic layer itself ----------------------------------------------------------

def test_every_metric_is_an_approved_definition_with_a_complete_recipe():
    defs = dictionary.definitions()
    for name, m in dictionary.load()["metrics"].items():
        assert name in defs, f"metric {name} is not an approved definition"
        assert m["keywords"] and m["steps"] and m["answer"]
        for s in m["steps"]:   # only known placeholders
            s.format(where="", per="", y1="", y2="")


def test_specific_metrics_come_before_general_ones():
    order = list(dictionary.load()["metrics"])
    assert order.index("gross_sales") < order.index("revenue")
    assert order.index("average_order_value") < order.index("order_count")
    assert order.index("returned_units") < order.index("units_sold")


# --- wired into the Analyst eval ---------------------------------------------------------

def test_rules_plan_scores_the_key_the_plan_names():
    tasks = load_tasks()
    task, check, note = with_rules_plan(*tasks["q19"])
    assert check["key"] == "share_pct" and task.steps and note == ""
    task, check, _ = with_rules_plan(*tasks["q09"])
    assert check["column"] == "stock_code" and "top 5" in task.output
