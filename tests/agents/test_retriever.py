"""Step 2.4: the Retriever (rules + catalog search, no model) and its after-checks."""

import pytest

from agents.retriever import (Retrieval, check_retrieval, definition_parts, definition_tables,
                              retrieve, unknown_names)
from data import dictionary
from evals.gold import load_questions
from evals.retriever_check import cases, judge

QUESTIONS = load_questions()
ANSWERABLE = [q for q in QUESTIONS if q["kind"] != "refusal"]


# --- the eval questions ---------------------------------------------------------

@pytest.mark.parametrize("q", ANSWERABLE, ids=[q["id"] for q in ANSWERABLE])
def test_every_needed_table_is_found(q):
    """Recall first: a missing table (no return_lines) makes the answer wrong."""
    r = retrieve(q["question"], rules_on=True)
    assert set(q["tables"]) <= set(r.tables), r.evidence
    assert not r.unsure, r.unsure


def test_extra_tables_stay_few():
    extra = sum(len(set(retrieve(q["question"], rules_on=True).tables) - set(q["tables"]))
                for q in ANSWERABLE)
    assert extra <= 5   # 4 when written: q15, q26 +return_lines; q23, q24 +sales_lines (rule 'revenue_is_net': 'most', 'sales')


def test_traps_are_never_chosen_for_the_eval_questions():
    """customers.first_invoice_date and order_lines are traps (2.4: 'orders' once came
    from the plain word in a definition formula)."""
    for q in ANSWERABLE:
        assert not {"customers", "order_lines", "orders"} & set(retrieve(q["question"], rules_on=True).tables), q["id"]


@pytest.mark.parametrize("q", [q for q in QUESTIONS if q["kind"] == "refusal"],
                         ids=lambda q: q["id"])
def test_refused_questions_get_no_tables(q):
    r = retrieve(q["question"], rules_on=True)
    assert r.early_exit and r.early_exit.reason == q["reason"] and r.tables == []


def test_evidence_says_why_each_table_was_chosen():
    r = retrieve("What was total revenue in 2010?", rules_on=True)
    assert any("revenue_is_net" in why for why in r.evidence["return_lines"])


def test_definition_candidates_include_the_right_one_for_clear_cases():
    for question, name in [("What is the average order value?", "average_order_value"),
                           ("What is our return rate?", "return_rate"),
                           ("What were gross sales in 2011, before returns?", "gross_sales")]:
        assert name in retrieve(question, rules_on=True).definitions


# --- the tricky phrasings: a floor, and the known gaps ---------------------------

def test_tricky_phrasings_do_not_get_worse():
    tricky = [(q, judge(q, retrieve(q["question"], rules_on=True)))
              for q in cases() if q["set"] == "tricky"]
    assert sum(j["ok"] for _, j in tricky) >= 10            # 10/18 when written
    assert sum(j["wrong_sure"] for _, j in tricky) <= 4      # t07 t08 t17 t18 (docs/design.md ADR-11)


@pytest.mark.parametrize("question, reason", [
    ("How did we do with the stuff people sent back?", "no_rule_matched"),
    ("Who is our biggest account?", "no_tables"),
])
def test_questions_without_keywords_are_flagged_not_guessed_silently(question, reason):
    assert reason in retrieve(question, rules_on=True).unsure


def test_with_no_rule_the_best_search_table_is_a_flagged_guess():
    r = retrieve("How many stock write-offs were there?", rules_on=True)
    assert r.tables == ["order_lines"] and "no_tables" in r.unsure
    assert "a guess" in r.evidence["order_lines"][0]


# --- dictionary links ----------------------------------------------------------

def test_every_rule_lists_only_real_tables():
    tables = dictionary.tables()
    for name, rule in dictionary.load()["rules"].items():
        assert "tables" in rule, f"rule {name} has no 'tables' list"
        assert set(rule["tables"]) <= set(tables), name


def test_definition_parts_follow_the_formula():
    assert set(definition_parts("return_rate")) == {"return_rate", "returns_value", "gross_sales"}
    assert set(definition_parts("customer_spend")) == {"customer_spend", "revenue",
                                                       "gross_sales", "returns_value"}
    # 'revenue' in "sum(sales_lines.revenue)" is a column, not the net definition (2.4 bug)
    assert definition_parts("gross_sales") == ["gross_sales"]


@pytest.mark.parametrize("name, tables", [
    ("gross_sales", ["sales_lines"]),
    ("returns_value", ["return_lines"]),
    ("return_rate", ["return_lines", "sales_lines"]),
    ("repeat_customer", ["sales_lines"]),   # "2 or more orders" is not the orders table
    ("month", []),
])
def test_definition_tables(name, tables):
    assert sorted(definition_tables(name)) == sorted(tables)


# --- rules off ------------------------------------------------------------------

def test_rules_off_gives_everything():
    r = retrieve("Which customers spent the most?", rules_on=False)
    assert r.tables == list(dictionary.tables()) and r.definitions == list(dictionary.definitions())


# --- after-checks ----------------------------------------------------------------

@pytest.mark.parametrize("q", cases(), ids=lambda q: q["id"])
def test_real_selections_name_only_real_things(q):
    assert unknown_names(retrieve(q["question"], rules_on=True)) == []


@pytest.mark.parametrize("field, value, says", [
    ("tables", ["customer_table"], "table 'customer_table' does not exist"),
    ("tables", ["sales_line"], "did you mean 'sales_lines'"),
    ("columns", {"sales_lines": ["Price"]}, "did you mean 'unit_price'"),
    ("columns", {"sales_lines": ["InvoiceDate"]}, "did you mean 'invoice_date'"),
    ("definitions", ["net_revenue"], "definition 'net_revenue' does not exist"),
    ("rules", ["always_net"], "rule 'always_net' does not exist"),
])
def test_invented_names_are_caught_with_the_real_name(field, value, says):
    r = Retrieval("q", tables=["sales_lines"])
    setattr(r, field, value)
    failed = [c for c in check_retrieval(r, rules_on=True) if not c.passed]
    assert failed and failed[0].name == "names_exist" and says in failed[0].message


def test_names_check_is_essential_but_has_tables_is_a_rule():
    r = Retrieval("q", tables=["made_up"])
    on = {c.name for c in check_retrieval(r, rules_on=True)}
    off = {c.name for c in check_retrieval(r, rules_on=False)}
    assert on == {"names_exist", "has_tables"} and off == {"names_exist"}


def test_an_answerable_question_with_no_tables_fails():
    failed = [c.name for c in check_retrieval(Retrieval("q"), rules_on=True) if not c.passed]
    assert failed == ["has_tables"]
