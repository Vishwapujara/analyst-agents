"""Step 2.11: record and replay. A scripted run is recorded as a baseline, and
agents are replayed from it; the promotion rule and the which-tests rule.
No provider, no keys (runs on CI)."""

import json

from agents.analyst import AnalystTask
from agents.pipeline import answer
from evals import baseline as bl
from evals.agent_check import check_planner, check_retriever, check_writer
from evals.gold import load_questions
from evals.which_tests import FULL, PYTEST, SMOKE, plan_tests
from tests.agents.test_pipeline import APPROVE, CODE, PLAN, UK, ScriptedModel, ran, sandbox

Q = {q["id"]: q for q in load_questions()}


def recorded(question=Q["q03"]["question"], model=None, run=None):
    a = answer(question, model=model or ScriptedModel(CODE, APPROVE), run_code=run or sandbox(ran(UK)),
               save=None)
    return a, json.loads(json.dumps(bl.agent_io(a), default=str))   # as it is saved: JSON


def entry(io, correct=True):
    return {"correct": correct, "status": "done", "agents": io}


# --- recording ---------------------------------------------------------------------

def test_a_full_run_records_every_agents_input_and_output():
    a, io = recorded()
    assert list(io) == ["retriever", "planner", "analyst", "reviewer", "writer"]
    assert io["planner"]["input"]["retrieval"]["tables"] == a.retrieval.tables
    assert AnalystTask(**io["analyst"]["input"]).steps == a.plan.steps       # replayable as is
    assert io["analyst"]["output"]["result"]["value"]["net_revenue"] == 7590460.61
    assert io["reviewer"]["output"] == {"verdict": "approve", "cause": None, "by": "model"}
    assert io["writer"]["output"]["by"] == "template"


def test_a_run_records_only_the_agents_it_reached():
    _, early = recorded("What was our profit margin in 2011?", ScriptedModel(), sandbox())
    refuse = {**PLAN, "answerable": False, "missing_data": "supplier costs"}
    _, refused = recorded("How much did we earn after paying our suppliers?",
                          ScriptedModel(f"```json\n{json.dumps(refuse)}\n```"), sandbox())
    assert early == {} and list(refused) == ["retriever", "planner"]


def test_a_saved_plan_comes_back_with_the_same_meaning():
    a, io = recorded()
    back = bl.plan_from(io["planner"]["output"])
    assert bl.meaning("planner", bl.plan_dict(back)) == bl.meaning("planner", bl.plan_dict(a.plan))


# --- replay --------------------------------------------------------------------------

def test_replaying_the_rule_planner_and_retriever_matches_the_baseline_with_no_model():
    _, io = recorded()
    ok, detail, out = check_planner(Q["q03"], entry(io), {}, "t", None)
    assert ok is True and bl.meaning("planner", out) == bl.meaning("planner", io["planner"]["output"])
    ok, detail, _ = check_retriever(Q["q03"], entry(io), {}, "t", None)
    assert ok is True


def test_a_plan_that_changes_meaning_is_flagged_not_passed():
    _, io = recorded()
    io["planner"]["output"]["filters"] = {"country": "France"}       # the baseline said otherwise
    ok, detail, _ = check_planner(Q["q03"], entry(io), {}, "t", None)
    assert ok is None and "filters" in detail


def test_replaying_the_writer_checks_its_numbers_and_sections():
    _, io = recorded()
    ok, detail, out = check_writer(Q["q03"], entry(io), {}, "t", None)
    assert ok is True and out["by"] == "template" and "£7,590,460.61" in out["sentence"]


# --- the baseline's rules ------------------------------------------------------------

def base(made, **correct):
    return {"made_from": made, "rules": "on",
            "questions": {q: {"correct": c, "agents": {"analyst": {"output": {"status": "ok", "result": made,
                                                                              "code": made}}}}
                          for q, c in correct.items()}}


def test_a_new_run_replaces_a_question_only_if_at_least_as_correct():
    old = base("run1", q01=True, q02=False, q03=True)
    new = base("run2", q01=True, q02=True, q03=False, q04=True)
    merged, replaced, kept = bl.promote(new, old)
    assert replaced == ["q01", "q02", "q04"] and kept == ["q03"]
    assert merged["questions"]["q03"]["agents"]["analyst"]["output"]["result"] == "run1"
    assert bl.promote(new, None)[1] == ["q01", "q02", "q03", "q04"]          # the first baseline


def test_changes_are_found_by_meaning_not_wording():
    old, new = base("r", q01=True), base("r", q01=True)
    new["questions"]["q01"]["agents"]["analyst"]["output"]["code"] = "different code, same result"
    assert bl.changed_agents(new, old, ["q01"]) == []
    new["questions"]["q01"]["agents"]["analyst"]["output"]["result"] = "another number"
    assert bl.changed_agents(new, old, ["q01"]) == ["analyst"]
    assert bl.after("analyst") == ["reviewer", "writer"] and bl.after("writer") == []


# --- which tests run when --------------------------------------------------------------

def test_one_agent_changed_runs_its_replay_check_and_the_smoke_test():
    cmds, why = plan_tests(["prompts/analyst.md"])
    assert cmds == [PYTEST, "uv run python -m evals.agent_check --agent analyst", SMOKE]


def test_rules_config_or_several_agents_run_the_full_eval():
    assert plan_tests(["rules/checks.py"])[0] == [PYTEST, FULL]
    assert plan_tests(["config/models.yaml"])[0] == [PYTEST, FULL]
    assert plan_tests(["agents/planner/rules_planner.py", "prompts/writer.md"])[0] == [PYTEST, FULL]


def test_docs_and_tests_only_need_pytest():
    assert plan_tests(["docs/design.md", "tests/test_tracing.py", "observability/tracing.py"])[0] == [PYTEST]
    assert plan_tests([]) == ([], "nothing changed")
