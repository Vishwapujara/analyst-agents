"""Step 2.7: the Writer: number formatting, the report template, chart rules,
the template sentence, the number check, and the model path (scripted).
Hand-built results, so these run without data, a model or keys."""

import pytest

from agents.planner import Plan
from agents.writer import ReportInput, build_report
from agents.writer.agent import FALLBACK, form_problem, write
from agents.writer.number_check import unsupported
from agents.writer.numbers import kind, label, show
from agents.writer.report import chart_spec, limitations, result_table
from agents.writer.sentence import period_words, template_sentence
from tests.agents.test_model_planner import ScriptedModel


def df(columns, rows):
    return {"type": "dataframe", "columns": columns, "rows": rows,
            "shape": [len(rows), len(columns)], "truncated": False, "infinite": False}


def js(value):
    return {"type": "json", "value": value}


UK = js({"net_revenue": 7590460.61, "gross_sales": 8019210.82, "returns_value": 428750.21})
UK_PLAN = Plan("What was total revenue in the UK in 2011?", metric="revenue", answer="net_revenue",
               filters={"country": "United Kingdom", "period": "2011-01-01 to 2011-12-09"},
               steps=["gross_sales = ...", "returns_value = ...", "net_revenue = gross_sales - returns_value"],
               assumptions=["the data covers only 2011-01-01 to 2011-12-09 of 2011"],
               definitions=["revenue"])
MONTHS = df(["index", "month", "net_revenue"],
            [[0, "2011-10", 1061.0], [1, "2011-11", 1427.0], [2, "2011-12", 440.0], [3, "2011-09", 1010.0]])
MONTH_PLAN = Plan("Show monthly revenue for 2011.", metric="revenue", answer="net_revenue", group="month",
                  filters={"period": "2011-01-01 to 2011-12-09"})
TOP = df(["stock_code", "description", "net_revenue"],
         [["22423", "REGENCY CAKESTAND 3 TIER", 314045.02], ["21212", "PACK OF 72 RETROSPOT CAKE CASES", 9.5]])
TOP_PLAN = Plan("What were the top 2 products by revenue?", metric="revenue", answer="net_revenue",
                group="product", top_n=2)


# --- numbers ---------------------------------------------------------------------

@pytest.mark.parametrize("name, value, shown", [
    ("net_revenue", 7590460.61, "£7,590,460.61"), ("return_rate_pct", 3.6412, "3.64%"),
    ("order_count", 18223, "18,223"), ("customer_id", 18102.0, "18102"),
    ("stock_code", "85123A", "85123A"), ("units_sold", 2.5, "2.50"), ("net_revenue", None, "–"),
])
def test_numbers_are_shown_by_their_name(name, value, shown):
    assert show(name, value) == shown


def test_labels_read_as_words():
    assert label("net_revenue") == "Net revenue" and label("return_rate_pct") == "Return rate (%)"
    assert kind("returned_units") == "number" and kind("returns_value") == "money"


# --- the template ------------------------------------------------------------------

def test_a_dict_result_becomes_a_measure_value_table():
    t = result_table(UK)
    assert "| Net revenue | £7,590,460.61 |" in t and t.splitlines()[1] == "|---|---:|"


def test_reset_index_leftovers_are_not_shown():
    assert "Index" not in result_table(MONTHS) and "| 2011-11 | £1,427.00 |" in result_table(MONTHS)


def test_every_section_is_in_the_report():
    r = build_report(ReportInput(UK_PLAN.question, UK_PLAN, "result = 1", UK, run={"model_calls": 2}),
                     "Net revenue was £7,590,460.61.")
    for part in ["# What was total revenue in the UK in 2011?", "**Answer:** Net revenue was",
                 "## Result", "## How it was calculated", "1. gross_sales", "## Definitions",
                 "**Revenue:**", "## Assumptions and limitations", "## Code", "```python\nresult = 1",
                 "model calls: 2"]:
        assert part in r.markdown
    assert r.chart is None and list(r.files) == ["report.md"]       # one number: no chart


def test_revenue_over_a_period_says_returns_are_dated_when_they_happen():
    lims = limitations(ReportInput("q", UK_PLAN, "", UK))
    assert any("not the period of the original sale" in x for x in lims)


def test_only_useful_reviewer_notes_are_kept():
    notes = ["The result provides net revenue as requested.",
             "Rows with a missing customer_id were excluded from the ranking"]
    lims = limitations(ReportInput("q", TOP_PLAN, "", TOP, notes=notes))
    assert lims == ["Rows with a missing customer_id were excluded from the ranking."]


# --- the chart rules ------------------------------------------------------------------

def test_chart_rules():
    assert chart_spec(MONTH_PLAN, MONTHS) == ("line", "month", "net_revenue")
    assert chart_spec(TOP_PLAN, TOP) == ("bar", "description", "net_revenue")
    assert chart_spec(UK_PLAN, UK) is None                              # a single number
    assert chart_spec(TOP_PLAN, df(TOP["columns"], TOP["rows"][:1])) is None   # one bar is not a chart


def test_a_chart_is_drawn_and_saved_with_the_report():
    r = build_report(ReportInput(MONTH_PLAN.question, MONTH_PLAN, "", MONTHS), "x")
    assert r.chart.startswith(b"\x89PNG") and "![Chart of the result](chart.png)" in r.markdown
    assert set(r.files) == {"report.md", "chart.png"}


# --- the template sentence -----------------------------------------------------------------

def test_a_single_number_with_its_breakdown():
    s = template_sentence(UK_PLAN, UK)
    assert s == ("Net revenue in the United Kingdom in 2011 was £7,590,460.61 "
                 "(£8,019,210.82 gross sales minus £428,750.21 returns).")


@pytest.mark.parametrize("period, words", [
    ("2011-01-01 to 2011-12-09", "in 2011"), ("2010-01-01 to 2010-12-31", "in 2010"),
    ("2011-12-01 to 2011-12-09", "in December 2011"), ("2011-03-05 to 2011-04-02", "from 5 March 2011 to 2 April 2011"),
])
def test_periods_in_words(period, words):
    assert period_words(period) == words


def test_a_breakdown_leaves_the_partial_month_out_and_says_so():
    s = template_sentence(MONTH_PLAN, MONTHS)
    assert "highest in November 2011" in s and "lowest in September 2011" in s
    assert "December 2011 has only 9 days of data" in s


def test_a_top_n_names_the_rows():
    s = template_sentence(TOP_PLAN, TOP)
    assert s.startswith("The top 2 products by net revenue were REGENCY CAKESTAND 3 TIER (£314,045.02)")


def test_no_template_for_a_model_plan_or_a_share():
    assert template_sentence(Plan("q", source="model", answer="x"), UK) is None
    assert template_sentence(Plan("q", answer="share_pct"), js({"share_pct": 13.57})) is None


def test_every_template_sentence_passes_the_number_check():
    for plan, result in [(UK_PLAN, UK), (MONTH_PLAN, MONTHS), (TOP_PLAN, TOP)]:
        s = template_sentence(plan, result)
        assert unsupported(s, plan, result, plan.question) == [], s


# --- the number check --------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "Net revenue was £7,590,460.61.", "Net revenue was £7.59M.", "Net revenue was about £8M.",
    "Returns were £428,750.21 in 2011.", "December 2011 has only 9 days of data.",
])
def test_numbers_from_the_result_and_the_dates_pass(text):
    assert unsupported(text, UK_PLAN, UK, UK_PLAN.question) == []


@pytest.mark.parametrize("text, bad", [
    ("Net revenue was £7.58M.", "£7.58M"),                       # wrong at the precision shown
    ("Revenue grew 12% on 2010.", "12%"),                        # a number no code computed
    ("About 22% of lines had no customer ID.", "22%"),
    ("Returns took £3,000,000 off.", "£3,000,000"),
])
def test_invented_numbers_fail(text, bad):
    assert unsupported(text, UK_PLAN, UK, UK_PLAN.question) == [bad]


def test_numbers_inside_names_are_not_claims():
    assert unsupported("PACK OF 72 RETROSPOT CAKE CASES sold well.", TOP_PLAN, TOP, TOP_PLAN.question) == []


def test_a_percentage_may_match_a_fraction():
    assert unsupported("The share was 13.57%.", Plan("q"), js({"share": 0.1357}), "q") == []


# --- the Writer model path (scripted) ---------------------------------------------------------

SHARE = js({"share_pct": 13.57, "missing_customer_net_revenue": 2568345.0})
SHARE_PLAN = Plan("What share of revenue comes from purchases with no customer ID?", answer="share_pct",
                  steps=["share_pct = ..."])


def inp(notes=()):
    return ReportInput(SHARE_PLAN.question, SHARE_PLAN, "x = 1", SHARE, notes=list(notes))


def test_the_template_costs_no_model_call():
    model = ScriptedModel()
    r, w = write(ReportInput(UK_PLAN.question, UK_PLAN, "", UK), model=model)
    assert w.sentence_by == "template" and w.calls == 0 and model.calls == []


def test_the_model_writes_what_the_template_cannot():
    r, w = write(inp(), model=ScriptedModel("13.57% of net revenue comes from purchases with no customer ID."))
    assert (w.sentence_by, w.calls) == ("model", 1) and r.sentence.startswith("13.57%")
    assert r.markdown.count("13.57%") >= 2                         # the sentence and the table


def test_an_invented_number_gets_one_retry_naming_it():
    model = ScriptedModel("About 14% of revenue, up from 10% in 2010.", "13.57% of net revenue has no customer ID.")
    r, w = write(inp(), model=model)
    assert w.sentence_by == "model" and w.calls == 2 and "10%" in w.problems[0]
    assert "10%" in model.calls[1]["messages"][-1]["content"]


def test_a_list_is_named_as_a_list_not_as_bad_numbers():
    assert "list" in form_problem("Top products:\n1. A\n2. B")
    assert form_problem("One sentence. Two sentences.") is None


def test_two_bad_replies_fall_back_to_no_numbers():
    r, w = write(inp(), model=ScriptedModel("It was 99%.", "It was 98%."))
    assert w.sentence_by == "fallback" and r.sentence == FALLBACK


def test_a_note_with_an_invented_number_is_dropped():
    r, w = write(inp(notes=["About 22% of lines were excluded for a missing customer_id"]),
                 model=ScriptedModel("13.57% of net revenue has no customer ID."))
    assert w.dropped_notes and "22%" not in r.markdown
