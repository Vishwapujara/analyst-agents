"""The nightly evaluation (6.6): judged answers become one accuracy line."""

import json
from types import SimpleNamespace

import agents.pipeline
import evals.e2e_check
from services.evaluator import handler as ev
from services.orchestrator import handler as orch


def test_the_night_run_judges_each_question_and_logs_the_accuracy(monkeypatch, capsys):
    monkeypatch.setattr(orch, "load_keys", lambda: ["groq"])
    monkeypatch.setattr(orch, "load_data", lambda: None)
    monkeypatch.delenv("SANDBOX_FUNCTION", raising=False)
    asked = []

    def answer(question, **kw):
        asked.append(kw["run_id"])
        if "2010" in question:
            raise RuntimeError("model down")
        return SimpleNamespace(status="done")
    monkeypatch.setattr(agents.pipeline, "answer", answer)
    monkeypatch.setattr(evals.e2e_check, "judge", lambda q, a, gold: (q["id"] != "q05", "checked"))
    out = ev.run(["q03", "q05", "q13"])
    assert [r["id"] for r in out["rows"]] == ["q03", "q05", "q13"]
    assert out["correct"] == 1 and out["total"] == 3 and out["accuracy"] == 0.333
    assert out["rows"][2]["status"] == "error" and "model down" in out["rows"][2]["detail"]
    assert all(r.startswith("eval-") for r in asked)
    line = json.loads([x for x in capsys.readouterr().out.splitlines() if "eval_finished" in x][0])
    assert line["accuracy"] == 0.333


def test_the_judge_gets_that_questions_gold_answer(monkeypatch):
    # found in dev: the whole gold file was passed, every answer "can't score"
    from evals.analyst_check import GOLD
    monkeypatch.setattr(orch, "load_keys", lambda: ["groq"])
    monkeypatch.setattr(orch, "load_data", lambda: None)
    monkeypatch.delenv("SANDBOX_FUNCTION", raising=False)
    monkeypatch.setattr(agents.pipeline, "answer", lambda question, **kw: SimpleNamespace(status="done"))
    seen = []
    monkeypatch.setattr(evals.e2e_check, "judge", lambda q, a, gold: seen.append(gold) or (True, "ok"))
    ev.run(["q03"])
    assert seen == [json.loads(GOLD.read_text())["q03"]]
