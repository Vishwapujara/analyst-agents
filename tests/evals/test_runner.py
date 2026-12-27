"""Step 2.10: the eval runner's scoring and comparison (no models: fake rows)."""

from evals.e2e_check import _pct, comparison, eval_price, summarize


def row(qid, kind="number", correct=True, status="done", plan="rules", calls=2, tin=2000, tout=200,
        secs=10.0, send_backs=0, verdict="approve", stopped_by=None):
    return {"question_id": qid, "kind": kind, "correct": correct, "status": status, "plan_source": plan,
            "model_calls": calls, "input_tokens": tin, "output_tokens": tout, "groq_tokens": tin // 2,
            "cost_usd": 0.0, "cost_at_eval_price": (tin * 0.037 + tout * 0.17) / 1e6, "seconds": secs,
            "send_backs": send_backs, "stopped_by": stopped_by,
            "reviews": [{"verdict": verdict}] if status != "cant_answer" else []}


def test_percentiles_use_the_nearest_rank():
    xs = [float(x) for x in range(1, 21)]          # 1..20
    assert (_pct(xs, 0.5), _pct(xs, 0.95), _pct([], 0.5)) == (10.0, 19.0, 0.0)


def test_the_summary_counts_endings_cost_and_the_reviewers_misses():
    rows = [row("q01"), row("q02", correct=False), row("q03", correct=False, status="cant_answer", kind="table"),
            row("q27", kind="refusal", status="cant_answer", calls=0, tin=0, tout=0, secs=0.1),
            row("q04", status="failed", correct=False, verdict="reject", stopped_by="tokens", send_backs=2),
            {"question_id": "q05", "kind": "number", "correct": False, "status": "error", "seconds": 1.0}]
    s = summarize(rows)
    assert (s["correct"], s["answerable_correct"], s["answerable"]) == (2, 1, 5)
    assert (s["false_refusals"], s["failed"], s["errors"], s["stopped_by_limit"]) == (1, 1, 1, 1)
    assert s["approved_but_wrong"] == ["q02"]          # q04 was rejected; q03 never reached review
    assert s["input_tokens"] == 8000 and s["max_calls_one_run"] == 2
    assert s["cost_at_eval_price"] == round(4 * (2000 * 0.037 + 200 * 0.17) / 1e6, 4)


def test_the_comparison_is_a_markdown_table_with_both_columns():
    on, off = summarize([row("q01")]), summarize([row("q01", correct=False, plan="model", calls=4)])
    t = comparison(on, off)
    assert t.splitlines()[0] == "| | Rules on | Rules off |"
    assert "| Correct | 1/1 | 0/1 |" in t and "| Model calls | 2 | 4 |" in t


def test_the_eval_price_comes_from_the_config_without_a_key():
    assert eval_price() == (0.037, 0.17)
