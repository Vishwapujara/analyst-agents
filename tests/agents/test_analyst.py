"""Step 2.2: the Analyst agent, its fix loop, after-checks and context budget.

The model is scripted (a list of replies), so these tests are free, fast and
repeatable. Most use the real sandbox, so the code really runs on the data.
One test replays a real recorded model response end to end.
"""

import json
from pathlib import Path

import pytest

from agents.analyst import MAX_FIXES, AnalystTask, extract_code, run_analyst
from agents.analyst.checks import check_result, problem_from_run
from agents.analyst.prompt import (estimate_tokens, first_messages, summarize_result,
                                   system_prompt, trim_traceback)
from agents.model_layer import ModelResponse
from evals import analyst_check
from mcp_servers.sandbox.runner import SandboxResult
from tests.markers import needs_data

ROOT = Path(__file__).resolve().parents[2]
GOLD = json.loads((ROOT / "evals" / "gold_answers.json").read_text())

Q01 = AnalystTask(
    question="What was the total revenue across the whole dataset?",
    steps=["gross_sales = sum of sales_lines.revenue",
           "returns_value = sum of return_lines.returns_value",
           "net_revenue = gross_sales - returns_value"],
    tables=["sales_lines", "return_lines"],
    output="a dict with keys net_revenue, gross_sales, returns_value",
    rules=["revenue_is_net"], definitions=["revenue"],
)

GOOD_Q01 = """```python
gross = load_table('sales_lines')['revenue'].sum()
returns = load_table('return_lines')['returns_value'].sum()
result = {'net_revenue': gross - returns, 'gross_sales': gross, 'returns_value': returns}
```"""
WRONG_COLUMN = "```python\nresult = load_table('sales_lines')['Revenue'].sum()\n```"
# A column that exists in the data but was lost in an earlier step: only
# running the code finds it (the kind of error qwen made in 2.2, q09).
LOST_COLUMN = """```python
s = load_table('sales_lines').groupby('stock_code')[['revenue']].sum()
result = s['description'].iloc[0]
```"""
UK_FILTER = """```python
s = load_table('sales_lines')
result = {'net_revenue': s.loc[s.country == 'UK', 'revenue'].sum()}
```"""


def reply(text: str, finish: str = "stop", tokens: tuple[int, int] = (100, 50)) -> ModelResponse:
    return ModelResponse(text=text, tool_calls=[], finish_reason=finish,
                         input_tokens=tokens[0], output_tokens=tokens[1], reasoning_tokens=0,
                         cost_usd=0.0, provider="fake", model="fake", latency_ms=1)


class ScriptedModel:
    """Stands in for complete(): returns the next scripted reply, remembers each call."""

    def __init__(self, *replies: str | ModelResponse):
        self.replies = [r if isinstance(r, ModelResponse) else reply(r) for r in replies]
        self.calls: list[dict] = []

    def __call__(self, agent, messages, **kwargs):
        self.calls.append({"agent": agent, "messages": messages, **kwargs})
        return self.replies.pop(0)

    def prompt(self, i: int) -> str:
        return "\n".join(m["content"] for m in self.calls[i]["messages"])


def fake_run(*results: SandboxResult):
    queue = list(results)
    return lambda code: queue.pop(0)


TIMEOUT = SandboxResult("timeout", "too_heavy", stdout="", message="stopped after 30 s",
                        duration_ms=30_000, peak_memory_mb=400)
CRASH = SandboxResult("crashed", "sandbox", stdout="", error_type="Crash",
                      message="the process ended without a result (exit code -11)")
OK = SandboxResult("ok", None, stdout="", result={"type": "scalar", "value": 1.5})


# --- extracting the code ------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("```python\nx = 1\n```", "x = 1\n"),
    ("Here you go:\n```py\nx = 1\n```\nDone.", "x = 1\n"),
    ("```\nx = 1\n```", "x = 1\n"),
    ("```python\nfirst = 1\n```\nBetter:\n```python\nsecond = 2\n```", "second = 2\n"),
    ("x = 1", None),
    ("```python\nx = 1\n", None),           # cut off: no closing fence
    ("```python\n   \n```", None),
])
def test_extract_code(text, expected):
    assert extract_code(text) == expected


# --- the loop -----------------------------------------------------------------

@needs_data   # runs the real sandbox on the real tables
def test_good_code_first_time_matches_gold_answer():
    model = ScriptedModel(GOOD_Q01)
    out = run_analyst(Q01, model=model)
    assert out.status == "ok" and out.fixes == 0
    assert out.result["value"]["net_revenue"] == pytest.approx(GOLD["q01"]["value"], rel=1e-6)
    assert model.calls[0]["agent"] == "analyst"
    assert model.calls[0]["reasoning_effort"] is None      # first call: configured effort
    assert model.calls[0]["step"] == "analyst.write"


@needs_data   # runs the real sandbox on the real tables
def test_a_bug_is_fixed_with_the_error_shown():
    model = ScriptedModel(LOST_COLUMN, GOOD_Q01)
    out = run_analyst(Q01, model=model)
    assert out.status == "ok" and out.fixes == 1
    fix = model.prompt(1)
    assert "s['description'].iloc[0]" in fix               # the latest code
    assert "KeyError" in fix and "line 2" in fix           # the error and where
    assert "Problem (bug)" in fix and "Fix the code" in fix
    assert model.calls[1]["reasoning_effort"] == "low"
    assert model.calls[1]["step"] == "analyst.fix1"
    assert out.attempts[0].run.error_type == "KeyError"   # full output kept


@needs_data   # runs the real sandbox on the real tables
def test_an_invented_column_is_caught_before_running():
    model = ScriptedModel(WRONG_COLUMN, GOOD_Q01)
    out = run_analyst(Q01, model=model)
    assert out.status == "ok" and out.fixes == 1
    first = out.attempts[0]
    assert first.run is None and first.sandbox_ms == 0          # never ran
    assert first.problem.summary == "unknown column 'Revenue' at line 1 (did you mean 'revenue'?)"
    assert "Columns that exist: sales_lines: line_id, invoice" in model.prompt(1)
    assert [c.name for c in first.checks] == ["columns_exist", "whole_days"] and not first.checks[0].passed
    assert [c.name for c in out.attempts[1].checks][:3] == ["columns_exist", "whole_days", "result_is_set"]


@needs_data   # runs the real sandbox on the real tables
def test_a_filter_that_matches_nothing_is_sent_back():
    model = ScriptedModel(UK_FILTER, GOOD_Q01)
    out = run_analyst(Q01, model=model)
    assert out.status == "ok" and out.fixes == 1
    assert "filter matched no rows" in out.attempts[0].problem.summary
    assert "country names" in model.prompt(1)


def test_too_heavy_asks_for_a_lighter_approach():
    model = ScriptedModel("```python\nresult = 1\n```", "```python\nresult = 2\n```")
    out = run_analyst(Q01, model=model, run_code=fake_run(TIMEOUT, OK))
    assert out.status == "ok"
    fix = model.prompt(1)
    assert "Problem (too_heavy)" in fix and "lighter approach" in fix
    assert "Fix the code" not in fix


@needs_data   # runs the real sandbox on the real tables
def test_repeated_code_is_not_run_again_and_the_model_is_told():
    model = ScriptedModel(LOST_COLUMN, LOST_COLUMN, GOOD_Q01)
    out = run_analyst(Q01, model=model)
    assert out.status == "ok" and out.fixes == 2
    second = out.attempts[1]
    assert second.run is None and second.sandbox_ms == 0           # not run again
    assert second.problem.summary.startswith("the same code as attempt 1 again: KeyError")
    assert "do not send it again" in model.prompt(2)


@needs_data   # runs the real sandbox on the real tables
def test_retry_limit_then_a_clear_failure():
    model = ScriptedModel(*[LOST_COLUMN] * (MAX_FIXES + 1))
    out = run_analyst(Q01, model=model)
    assert out.status == "failed"
    assert len(model.calls) == MAX_FIXES + 1 == len(out.attempts)
    assert f"after {MAX_FIXES} fixes" in out.reason and "KeyError" in out.reason


@needs_data   # runs the real sandbox on the real tables
def test_reply_without_code_block():
    model = ScriptedModel("The answer is about 19 million.", GOOD_Q01)
    out = run_analyst(Q01, model=model)
    assert out.status == "ok"
    assert out.attempts[0].problem.kind == "format" and out.attempts[0].run is None
    fix = model.prompt(1)
    assert "about 19 million" in fix and "exactly one ```python code block" in fix


@needs_data   # runs the real sandbox on the real tables
def test_cut_off_reply_asks_for_shorter_code():
    model = ScriptedModel(reply("```python\nx = 1\n# and so on", finish="length"), GOOD_Q01)
    out = run_analyst(Q01, model=model)
    assert out.status == "ok"
    assert "cut off" in out.attempts[0].problem.summary


def test_sandbox_failure_stops_without_burning_tokens():
    model = ScriptedModel("```python\nresult = 1\n```")
    out = run_analyst(Q01, model=model, run_code=fake_run(CRASH))
    assert out.status == "failed" and len(model.calls) == 1
    assert out.reason.startswith("sandbox failure")


@needs_data   # runs the real sandbox on the real tables
def test_tokens_are_added_up():
    model = ScriptedModel(reply(WRONG_COLUMN, tokens=(900, 60)), reply(GOOD_Q01, tokens=(1100, 80)))
    out = run_analyst(Q01, model=model)
    assert (out.input_tokens, out.output_tokens) == (2000, 140)
    assert all(a.prompt_tokens_estimate > 0 for a in out.attempts)


# --- context budget -----------------------------------------------------------

def errors(n: int) -> list[str]:
    return [f"```python\nattempt_{i} = 1\nresult = load_table('sales_lines')['revenue'].sum() + undefined_{i}\n```"
            for i in range(n)]


@needs_data   # runs the real sandbox on the real tables
def test_fix_prompts_do_not_grow_with_attempts():
    model = ScriptedModel(*errors(MAX_FIXES + 1))
    run_analyst(Q01, model=model)
    sizes = [estimate_tokens(c["messages"]) for c in model.calls]
    # every fix call has 2 messages: system + one user message, no history
    assert all(len(c["messages"]) == 2 for c in model.calls)
    # the 3rd fix adds only 2 earlier-error lines, each at most 300 characters (~75 tokens)
    assert sizes[3] - sizes[1] <= 2 * 300 // 4 + 10
    assert sizes[3] - sizes[2] < sizes[1] - sizes[0]       # far less than resending a call
    last = model.prompt(3)
    assert "attempt_2 = 1" in last                       # latest code
    assert "attempt_0 = 1" not in last and "attempt_1 = 1" not in last   # older code is not
    assert "attempt 1: NameError" in last and "attempt 2: NameError" in last


@needs_data   # runs the real sandbox on the real tables
def test_system_prompt_is_the_same_on_every_call():
    model = ScriptedModel(WRONG_COLUMN, GOOD_Q01)
    run_analyst(Q01, model=model)
    assert model.calls[0]["messages"][0] == model.calls[1]["messages"][0]


def test_huge_sandbox_output_is_trimmed():
    tb = "\n".join(f"  frame {i}" for i in range(500)) + "\nValueError: boom"
    big = SandboxResult("error", "bug", stdout="x" * 50_000, error_type="ValueError",
                        message="boom", line=3, source_line="y = f(x)", traceback=tb)
    model = ScriptedModel("```python\nresult = 1\n```", "```python\nresult = 2\n```")
    run_analyst(Q01, model=model, run_code=fake_run(big, OK))
    growth = estimate_tokens(model.calls[1]["messages"]) - estimate_tokens(model.calls[0]["messages"])
    assert growth < 700
    assert "ValueError: boom" in model.prompt(1)          # the end of the traceback stays
    assert "frame 10\n" not in model.prompt(1)


def test_trim_traceback_keeps_the_last_lines():
    tb = "\n".join(str(i) for i in range(30))
    kept = trim_traceback(tb).splitlines()
    assert kept[0] == "[... 20 lines cut ...]" and kept[-1] == "29" and len(kept) == 11


def test_summarize_result_shows_shape_and_20_rows():
    result = {"type": "dataframe", "shape": [100, 2], "columns": ["k", "v"],
              "rows": [[i, i * 1.5] for i in range(100)], "truncated": False}
    text = summarize_result(result)
    assert "100 rows x 2 columns" in text and "19 | 28.5" in text
    assert "20 | 30.0" not in text and "80 more rows" in text


# --- after-checks -------------------------------------------------------------

def df(columns, rows):
    return {"type": "dataframe", "shape": [len(rows), len(columns)], "columns": columns,
            "rows": rows, "truncated": False}


@pytest.mark.parametrize("result, problem", [
    (None, "did not set"),
    ({"type": "scalar", "value": None}, "empty"),
    ({"type": "scalar", "value": float("nan")}, "empty"),
    ({"type": "scalar", "value": 0}, "filter matched no rows"),
    ({"type": "json", "value": {"net_revenue": 0.0, "gross_sales": 0.0}}, "filter matched no rows"),
    ({"type": "json", "value": {}}, "empty"),
    ({"type": "json", "value": {"net_revenue": float("nan")}}, "empty values"),
    ({"type": "json", "value": {"net_revenue": -5.0}}, "negative"),
    ({"type": "json", "value": {"return_rate_pct": 140.0}}, "0 to 100"),
    (df(["country", "net_revenue"], []), "0 rows"),
    (df(["month", "share_pct"], [["2011-01", 30.0], ["2011-02", 130.0]]), "0 to 100"),
    (df(["stock_code", "net_revenue"], [["a", -10.0], ["b", 3.0]]), "negative total"),
    (df(["country", "net_revenue"], [["x", None], ["y", None]]), "all values missing"),
    ({"type": "other", "repr": "<object>"}, "must be a number"),
    # gross - returns for a customer with no returns: NaN instead of the gross (2.2, q16)
    (df(["customer_id", "net_revenue"], [[1, 5.0], [2, None]]), "1 missing values"),
    # a total copied onto every month (2.3, q04 with rules off)
    (df(["month", "net_revenue"], [["2009-12", 19643861.637], ["2011-01", 19643861.637],
                                   ["2010-01", 19643861.637]]), "same net_revenue"),
    # a pandas Series put in a dict arrives as its printed text (2.5, q25 without a plan)
    ({"type": "json", "value": {"return_rate_pct": "0    3.647259\ndtype: float64"}}, "not a number"),
    # a division by zero (2.5, q12 end to end: average order value = inf)
    ({"type": "json", "value": {"average_order_value": float("inf"), "order_count": 3.0}}, "division by zero"),
    (df(["month", "net_revenue"], [["2011-01", 5.0], ["2011-02", float("-inf")]]), "division by zero"),
])
def test_after_checks_catch_impossible_results(result, problem):
    assert problem in check_result(result)


@pytest.mark.parametrize("result", [
    {"type": "scalar", "value": 497.11},
    df(["month", "net_revenue"], [["2011-01", 5.0], ["2011-02", 5.0]]),   # 2 equal rows can happen
    # found on real correct answers (2.3): blank returns = no returns; a constant context column
    df(["month", "returns_value", "net_revenue"], [["2011-01", None, 5.0], ["2011-02", 1.0, 7.0]]),
    df(["customer_id", "net_revenue", "excluded_revenue"],
       [[1, 9.0, 0.0], [2, 8.0, 0.0], [3, 7.0, 0.0]]),
    {"type": "json", "value": {"net_revenue": 18927399.07, "gross_sales": 19643861.64}},
    {"type": "json", "value": {"return_rate_pct": 3.65, "returns_value": 716462.57}},
    {"type": "json", "value": {"net_revenue": 5.0, "top_country": "EIRE"}},   # a text value is fine
    # one product returned more than sold within the data is possible
    df(["stock_code", "net_revenue"], [["a", -10.0], ["b", 300.0]]),
    df(["month", "net_revenue", "customer_id"], [["2011-01", 5.0, None], ["2011-02", 7.0, 12]]),
])
def test_after_checks_accept_sane_results(result):
    assert check_result(result) is None


def test_problem_kinds_follow_the_sandbox():
    assert problem_from_run(TIMEOUT)[0].kind == "too_heavy"
    assert problem_from_run(CRASH)[0].kind == "sandbox"
    assert problem_from_run(OK)[0] is None
    bug = SandboxResult("error", "bug", stdout="", error_type="KeyError", message="'x'",
                        line=2, source_line="df['x']", traceback="KeyError: 'x'")
    p, _ = problem_from_run(bug)
    assert p.kind == "bug" and p.summary == "KeyError at line 2: df['x']: 'x'"


# --- prompt -------------------------------------------------------------------

def test_prompt_has_only_the_plans_tables_rules_and_definitions():
    task = AnalystTask(question="q", steps=["s"], tables=["sales_lines"],
                       rules=["missing_customers"], definitions=["average_order_value"])
    text = system_prompt(task)
    assert "Table sales_lines" in text and "Table return_lines" not in text
    assert "22% of sales lines have no customer_id" in text
    assert "average_order_value = gross_sales / order_count" in text
    assert "December 2011 is a partial month" in text   # coverage always included


def test_first_prompt_is_small():
    assert estimate_tokens(first_messages(Q01)) < 1500


@pytest.mark.parametrize("field, value", [
    ("tables", ["invoices"]), ("rules", ["no_such_rule"]), ("definitions", ["profit"]),
])
def test_unknown_names_in_a_plan_are_refused(field, value):
    task = AnalystTask(question="q", steps=["s"], tables=["sales_lines"])
    setattr(task, field, value)
    with pytest.raises(ValueError, match="unknown"):
        system_prompt(task)


# --- hand-written plans and scoring (evals/analyst_check.py) -------------------

def test_every_hand_written_plan_builds_a_prompt():
    tasks = analyst_check.load_tasks()
    assert len(tasks) >= 10
    for qid, (task, check) in tasks.items():
        assert qid in GOLD and GOLD[qid]["kind"] == check["kind"]
        assert estimate_tokens(first_messages(task)) < 2000


def test_scoring():
    num = {"type": "json", "value": {"net_revenue": 18_927_399.07 * 1.004}}
    assert analyst_check.score(num, {"kind": "number", "key": "net_revenue"}, GOLD["q01"])[0]
    num["value"]["net_revenue"] = 19_643_861.64   # gross instead of net: 3.8% off
    assert not analyst_check.score(num, {"kind": "number", "key": "net_revenue"}, GOLD["q01"])[0]
    months = df(["month", "net_revenue"], [["2011-11-01T00:00:00.000", 1.0]])
    assert analyst_check.score(months, {"kind": "ranking", "column": "month"}, GOLD["q04"])[0]
    customers = df(["customer_id", "net_revenue"], [[18102.0, 1.0]])
    assert analyst_check.score(customers, {"kind": "ranking", "column": "customer_id"}, GOLD["q16"])[0]
    assert not analyst_check.score(None, {"kind": "number", "key": "x"}, GOLD["q01"])[0]


# --- a real recorded run, replayed -------------------------------------------

@needs_data   # runs the real sandbox on the real tables
def test_replay_of_a_real_analyst_run_on_q01(monkeypatch):
    """qwen2.5-coder:7b's real reply for the q01 plan, run in the real sandbox.

    The recording is keyed by the exact prompt, so changing the prompt makes
    this fail with MissingRecording. Then delete the old file and re-record
    with Ollama running:
        uv run python -m evals.analyst_check --only q01 --record tests/fixtures/llm/analyst
    """
    from agents.model_layer.replay import recordings
    monkeypatch.delenv("MODEL_PROFILE", raising=False)
    task, _ = analyst_check.load_tasks()["q01"]
    with recordings(ROOT / "tests" / "fixtures" / "llm" / "analyst"):
        out = run_analyst(task, profile="local")
    assert out.status == "ok"
    assert out.result["value"]["net_revenue"] == pytest.approx(GOLD["q01"]["value"], rel=1e-6)
    assert out.input_tokens > 0       # real token counts from the recording


# --- whole_days (2.6): a datetime compared with a date stops at midnight ------------

from agents.analyst.checks import whole_days   # noqa: E402


@pytest.mark.parametrize("code", [
    "d = s[(s['invoice_date'] >= '2011-01-01') & (s['invoice_date'] <= '2011-12-09')]",
    "d = s[s['first_purchase']<='2011-12-09']",
    "d = s[s['invoice_date'].between('2011-01-01', '2011-12-09')]",
])
def test_a_date_with_no_time_as_the_upper_bound_is_caught(code):
    msg = whole_days(code)
    assert "'2011-12-09'" in msg and "< '2011-12-10'" in msg


@pytest.mark.parametrize("code", [
    "d = s[(s['invoice_date'] >= '2011-01-01') & (s['invoice_date'] < '2011-12-10')]",
    "d = s[s['invoice_date'].dt.date <= pd.Timestamp('2011-12-09').date()]",
    "d = s[s['invoice_date'].dt.year == 2011]",
    "d = t[t['month'] <= '2011-12']",
])
def test_half_open_ranges_and_whole_dates_pass(code):
    assert whole_days(code) is None


def test_the_next_day_crosses_a_month():
    assert "< '2011-12-01'" in whole_days("x = s[s['invoice_date'] <= '2011-11-30']")
