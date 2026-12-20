"""Step 2.3: the rules layer: classifier, early exit, prompt builder, checks
framework, column check and adapters."""

from datetime import date

import pandas as pd
import pytest

from data import dictionary
from data.paths import table_path
from evals.gold import load_questions
from rules import adapters, prompts, switch
from rules.checks import Check, first_failure, run_checks
from rules.classifier import classify, keyword_pattern
from rules.columns import unknown_columns
from tests.markers import needs_data

QUESTIONS = load_questions()


# --- classifier -----------------------------------------------------------------

@pytest.mark.parametrize("q", QUESTIONS, ids=[q["id"] for q in QUESTIONS])
def test_classifier_finds_every_expected_tag(q):
    """The eval's tags are the minimum; extra tags are allowed (tag generously)."""
    got = classify(q["question"]).tags
    assert set(q["tags"]) <= set(got), f"missing {set(q['tags']) - set(got)}"


@pytest.mark.parametrize("q", QUESTIONS, ids=[q["id"] for q in QUESTIONS])
def test_early_exit_on_exactly_the_refusal_questions(q):
    exit_ = classify(q["question"]).early_exit
    if q["kind"] == "refusal":
        assert exit_ is not None and exit_.reason == q["reason"]
    else:
        assert exit_ is None, f"refused a good question: {exit_}"


def test_extra_tags_are_few():
    extra = sum(len(set(classify(q["question"]).tags) - set(q["tags"])) for q in QUESTIONS)
    assert extra <= 25   # 21 when written: mostly 'returns' on revenue questions, by design


@pytest.mark.parametrize("question, has, has_not, exit_reason", [
    # whole words: "net" is not in "internet", "age" is not in "average", "sold" not in "unsold"
    ("How many internet orders were there?", {"sales"}, {"returns"}, None),
    ("What is the average order value?", {"sales"}, {"unanswerable"}, None),
    ("Show unsold stock", set(), {"sales"}, None),
    # "income" means revenue here, not demographics (found while building 2.3)
    ("What was our income in 2011?", {"sales", "dates"}, {"unanswerable"}, None),
    # "cost" meaning price is answerable
    ("Which products cost the most?", {"sales"}, {"unanswerable"}, None),
    ("What was the cost of goods sold?", set(), set(), "profit"),
    ("Which product has the highest margin?", set(), set(), "profit"),
    ("What is the average age of our buyers?", {"customers"}, set(), "demographics"),
    ("Forecast revenue for 2012", set(), set(), "future"),
    ("What was revenue in 2007 and 2008?", set(), set(), "out_of_range"),
    # one year inside the data: the Planner handles it, no early exit
    ("Revenue from 2005 to 2011", {"sales", "dates"}, {"unanswerable"}, None),
    ("Which customers spent the most in December 2010?", {"customers", "sales", "dates"}, set(), None),
    ("What's the return rate by country?", {"returns", "sales"}, set(), None),
    ("REVENUE BY MONTH", {"sales", "dates"}, set(), None),   # case ignored
])
def test_tricky_phrasings(question, has, has_not, exit_reason):
    c = classify(question)
    assert has <= set(c.tags), c.tags
    assert not (has_not & set(c.tags)), c.tags
    assert (c.early_exit.reason if c.early_exit else None) == exit_reason


def test_matched_keywords_are_recorded_for_tracing():
    c = classify("Which customers spent the most in 2011?")
    assert "customers" in c.matched["customers"] and "2011" in c.matched["dates"]


@pytest.mark.parametrize("keyword, text, hit", [
    ("net", "net revenue", True), ("net", "internet", False), ("net", "net-30 terms", False),
    ("over time", "sales over  time", True), ("sell", "best-selling", False),
    ("customer", "the customer's orders", True), ("2011", "20110", False),
])
def test_keyword_pattern_matches_whole_words(keyword, text, hit):
    assert bool(keyword_pattern(keyword).search(text)) == hit


def test_every_rule_keyword_belongs_to_a_known_tag():
    tags = {"sales", "customers", "returns", "dates"}
    assert {r["tag"] for r in dictionary.load()["rules"].values()} <= tags


# --- prompt builder ---------------------------------------------------------------

def test_base_prompt_comes_from_the_prompts_folder():
    assert prompts.base("analyst").startswith("You are the Analyst")
    with pytest.raises(FileNotFoundError, match="prompts/nobody.md"):
        prompts.base("nobody")


def test_modules_follow_the_tags():
    names = prompts.modules_for_question("Which customers spent the most?", rules_on=True)
    assert "missing_customers" in names and "revenue_is_net" in names
    assert "date_coverage" not in names and "cancellations" not in names
    # in dictionary order, so the same question always gets the same prompt
    order = list(dictionary.load()["rules"])
    assert names == sorted(names, key=order.index)


def test_rules_off_gives_every_rule():
    assert prompts.modules_for_question("Which customers spent the most?", rules_on=False) == prompts.all_rules()


def test_retry_module_is_filled_in():
    assert prompts.module("retry", reason="cancellations left in") == \
        "A reviewer rejected an earlier analysis because: cancellations left in"


def test_rules_text_and_assemble():
    text = prompts.rules_text(["missing_customers"])
    assert text.startswith("Data rules:\n- About 22% of sales lines have no customer_id")
    assert prompts.rules_text([]) == ""
    with pytest.raises(ValueError, match="unknown rules"):
        prompts.rules_text(["no_such_rule"])
    assert prompts.assemble("a", "", "  ", "b\n") == "a\n\nb"


# --- checks framework -------------------------------------------------------------

CHECKS = [Check("essential", lambda v: None if v else "empty", essential=True),
          Check("sane", lambda v: None if v != 13 else "13 is unlucky")]


def test_checks_run_all_and_record_each():
    results = run_checks(CHECKS, 13, rules_on=True)
    assert [(r.name, r.passed) for r in results] == [("essential", True), ("sane", False)]
    assert first_failure(results).message == "13 is unlucky"


def test_rules_off_runs_only_essential_checks():
    assert [r.name for r in run_checks(CHECKS, 13, rules_on=False)] == ["essential"]
    assert first_failure(run_checks(CHECKS, 0, rules_on=False)).name == "essential"


@pytest.mark.parametrize("value, on", [("off", False), ("OFF", False), ("0", False),
                                       ("on", True), ("", True)])
def test_switch(monkeypatch, value, on):
    monkeypatch.setenv("RULES", value)
    assert switch.enabled() == on


# --- column check -----------------------------------------------------------------

def unknown(code: str):
    found = unknown_columns(code)
    return None if found is None else set(found)


@pytest.mark.parametrize("code, expected", [
    # names from the ORIGINAL dataset, which tutorials (and models) know
    ("s = load_table('sales_lines')\nresult = (s['Quantity'] * s['Price']).sum()", {"Quantity", "Price"}),
    ("s = load_table('sales_lines')\nresult = s.groupby('InvoiceDate')['revenue'].sum()", {"InvoiceDate"}),
    ("s = load_table('sales_lines')\nresult = s.dropna(subset=['Customer ID'])", {"Customer ID"}),
    ("s = load_table('sales_lines')\nresult = s['Revenue'].sum()", {"Revenue"}),
    ("s = load_table('sales_lines')\nresult = s.sort_values(by='total_revenue')", {"total_revenue"}),
    # a column of a table that wasn't loaded
    ("s = load_table('sales_lines')\nresult = s['returns_value'].sum()", {"returns_value"}),
])
def test_invented_columns_are_found(code, expected):
    assert unknown(code) == expected


@pytest.mark.parametrize("code", [
    # columns the code creates itself
    "s = load_table('sales_lines')\ns['month'] = s.invoice_date.dt.strftime('%Y-%m')\nresult = s.groupby('month')['revenue'].sum()",
    "s = load_table('sales_lines')\nt = s.groupby('country').agg(total=('revenue', 'sum'))\nresult = t.sort_values('total')",
    "s = load_table('sales_lines')\nt = s.groupby('country').size().reset_index(name='lines')\nresult = t['lines']",
    "s = load_table('sales_lines')\nt = s.rename(columns={'revenue': 'gross'})\nresult = t['gross'].sum()",
    "s = load_table('sales_lines')\nr = load_table('return_lines')\nt = s.merge(r, on='stock_code')\nresult = t['description_x']",
    "s = load_table('sales_lines')\nstats = {'gross': s['revenue'].sum()}\nresult = stats['gross']",
    # strings that pick ROWS, not columns
    "s = load_table('sales_lines')\nt = s.groupby('country')['revenue'].sum()\nresult = t['EIRE']",
    "s = load_table('sales_lines')\nt = s.set_index('invoice_date')\nresult = t.loc['2011-11', 'revenue'].sum()",
    "s = load_table('sales_lines')\nresult = s.loc[s.country == 'United Kingdom', 'revenue'].sum()",
    "s = load_table('sales_lines')\nresult = s.describe().loc['mean', 'revenue']",   # a snake_case ROW label
])
def test_created_columns_and_row_labels_are_not_false_alarms(code):
    assert unknown(code) == set()


REAL_QWEN_CODE = [  # working code qwen2.5-coder:7b wrote in 2.2 (q04, q21): no false alarms
    """sales = load_table('sales_lines')[['invoice_date', 'revenue']]
returns = load_table('return_lines')[['invoice_date', 'returns_value']]
gross_sales = sales.groupby(sales['invoice_date'].dt.to_period('M'))['revenue'].sum().reset_index()
gross_sales.columns = ['month', 'gross_sales']
returns_value = returns.groupby(returns['invoice_date'].dt.to_period('M'))['returns_value'].sum().reset_index()
returns_value.columns = ['month', 'returns_value']
table = pd.merge(gross_sales, returns_value, on='month', how='left').fillna(0)
table['net_revenue'] = table['gross_sales'] - table['returns_value']
result = table.sort_values('net_revenue', ascending=False).reset_index(drop=True)""",
    """sales = load_table('sales_lines')
sales_2010 = sales[sales['invoice_date'].dt.year == 2010]
sales_2011 = sales[sales['invoice_date'].dt.year == 2011]
customers_2010 = sales_2010['customer_id'].dropna().nunique()
customers_both_years = sales_2010[sales_2010['customer_id'].isin(sales_2011['customer_id'])]['customer_id'].dropna().nunique()
result = {'retention_pct': 100 * customers_both_years / customers_2010}""",
]


@pytest.mark.parametrize("code", REAL_QWEN_CODE)
def test_real_model_code_passes(code):
    assert unknown(code) == set()


@pytest.mark.parametrize("code", [
    "t = 'sales_lines'\ns = load_table(t)\nresult = s['Revenue'].sum()",    # table in a variable
    "result = 1 +",                                                         # doesn't parse
    "s = load_table('invoices')\nresult = s['x']",                          # unknown table: sandbox says so
])
def test_unsure_cases_say_nothing(code):
    assert unknown_columns(code) is None


# --- adapters ---------------------------------------------------------------------

@needs_data
def test_every_country_target_exists_in_the_data():
    countries = set(pd.read_parquet(table_path("sales_lines"), columns=["country"]).country.astype(str))
    assert set(adapters.COUNTRY_NAMES.values()) <= countries


@pytest.mark.parametrize("given, expected", [
    ("UK", "United Kingdom"), ("u.k.", "United Kingdom"), ("Great Britain", "United Kingdom"),
    ("Ireland", "EIRE"), ("United States", "USA"), ("South Africa", "RSA"),
])
def test_country_names_are_normalized_and_recorded(given, expected):
    value, change = adapters.normalize_country(given, rules_on=True)
    assert value == expected
    assert (change.field, change.before, change.after) == ("country", given, expected)


@pytest.mark.parametrize("given", ["United Kingdom", "Germany", "Brit", "Narnia"])
def test_unknown_or_already_right_countries_are_not_guessed(given):
    assert adapters.normalize_country(given, rules_on=True) == (given, None)


def test_rules_off_changes_nothing():
    assert adapters.normalize_country("UK", rules_on=False) == ("UK", None)
    assert adapters.normalize_period("2011", rules_on=False) == (None, None)


@pytest.mark.parametrize("given, start, end, partial", [
    ("2010", date(2010, 1, 1), date(2010, 12, 31), False),
    ("2011", date(2011, 1, 1), date(2011, 12, 9), True),            # data ends 9 Dec 2011
    ("2009", date(2009, 12, 1), date(2009, 12, 31), True),          # data starts 1 Dec 2009
    ("December 2011", date(2011, 12, 1), date(2011, 12, 9), True),
    ("Feb 2011", date(2011, 2, 1), date(2011, 2, 28), False),
    ("2010-11", date(2010, 11, 1), date(2010, 11, 30), False),
])
def test_periods_become_exact_dates_clipped_to_the_data(given, start, end, partial):
    period, change = adapters.normalize_period(given, rules_on=True)
    assert (period.start, period.end, period.partial) == (start, end, partial)
    assert change.field == "period" and change.before == given
    if partial:
        assert "the data covers only" in period.note and "(partial)" in change.after


@pytest.mark.parametrize("given", ["last quarter", "2008", "March 2012", "Smarch 2011", "2011-13"])
def test_periods_that_need_a_decision_or_are_outside_the_data_are_left_alone(given):
    assert adapters.normalize_period(given, rules_on=True) == (None, None)
