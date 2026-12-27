"""Record and replay (step 2.11): every agent's input and output, per question.

A full eval saves, for each question, what each agent was given and what it
returned (the checkpoints between agents):

    retriever  question                                → tables, prompt modules, definitions, unsure
    planner    question + the Retriever's output       → the plan
    analyst    the task (plan steps, tables, rules)    → code, result
    reviewer   question, plan, code, result            → verdict, cause
    writer     question, plan, code, result, notes     → sentence

That file is the **baseline** (evals/baseline/rules-on.json). To test one
changed agent, its saved inputs are replayed into it (evals/agent_check.py):
no need to rerun the agents before it, and their randomness doesn't leak in.

Rules for the baseline (build plan 2.11):
  - scored against the GOLD answers, not the old output: different isn't better
  - the old output is compared only to spot regressions, by meaning (numbers,
    columns, verdict), never by wording
  - a new run replaces a question's entry only if it is at least as correct
  - when an agent's entries change, every agent after it has stale inputs:
    rerun their checks too
Replay covers only the path that was recorded: the fix-the-error and
send-back loops are still tested by the full eval.
"""

import json
from dataclasses import asdict, fields
from pathlib import Path

from agents.planner import Plan

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "evals" / "baseline" / "rules-on.json"
AGENTS = ["retriever", "planner", "analyst", "reviewer", "writer"]   # in pipeline order
PLAN_FIELDS = {f.name for f in fields(Plan)} - {"changes"}


def plan_dict(p: Plan | None) -> dict | None:
    return {k: v for k, v in p.__dict__.items() if k in PLAN_FIELDS} if p else None


def plan_from(d: dict) -> Plan:
    return Plan(**{k: v for k, v in d.items() if k in PLAN_FIELDS})


def agent_io(a) -> dict:
    """Each agent's input and output in one finished run (an Answer). Only the
    agents the run reached, and for the latest plan/analysis/review."""
    io: dict[str, dict] = {}
    if a.retrieval is None:
        return io
    r = a.retrieval
    io["retriever"] = {"input": {"question": a.question},
                       "output": {"tables": r.tables, "rules": r.rules, "definitions": r.definitions,
                                  "columns": r.columns, "unsure": r.unsure,
                                  "unknown_words": r.unknown_words}}
    if a.plan is None:
        return io
    io["planner"] = {"input": {"question": a.question, "retrieval": io["retriever"]["output"]},
                     "output": plan_dict(a.plan)}
    if a.analysis is None:
        return io
    io["analyst"] = {"input": asdict(a.analysis.task),
                     "output": {"status": a.analysis.status, "code": a.analysis.code, "result": a.result}}
    if not a.reviews or a.analysis.status != "ok":
        return io
    v = a.reviews[-1]
    io["reviewer"] = {"input": {"question": a.question, "plan": plan_dict(a.plan),
                                "code": a.analysis.code, "result": a.result},
                      "output": {"verdict": v.verdict, "cause": v.cause, "by": v.source}}
    if a.report is None:
        return io
    io["writer"] = {"input": {"question": a.question, "plan": plan_dict(a.plan), "code": a.analysis.code,
                              "result": a.result, "notes": a.notes},
                    "output": {"sentence": a.report.sentence, "by": a.writing.sentence_by}}
    return io


def make(rows: list[dict], made_from: str, rules: str) -> dict:
    return {"made_from": made_from, "rules": rules,
            "questions": {r["question_id"]: {"correct": r["correct"], "status": r.get("status"),
                                             "agents": r.get("agents", {})} for r in rows}}


def load(path: Path = BASELINE) -> dict:
    return json.loads(path.read_text())


def promote(new: dict, old: dict | None) -> tuple[dict, list[str], list[str]]:
    """Merge a new run into the baseline: a question's entry is replaced only if
    the new one is at least as correct. Returns (baseline, replaced, kept_old)."""
    if old is None:
        return new, sorted(new["questions"]), []
    merged = {**old, "made_from": f"{old['made_from']} + {new['made_from']}", "questions": dict(old["questions"])}
    replaced, kept = [], []
    for qid, entry in new["questions"].items():
        before = old["questions"].get(qid)
        if before is None or entry["correct"] >= before["correct"]:
            merged["questions"][qid] = entry
            replaced.append(qid)
        else:
            kept.append(qid)        # the new run got it wrong; the old, correct entry stays
    return merged, replaced, kept


# What an output MEANS, per agent: compared to spot changes; wording is ignored
MEANING = {
    "retriever": ["tables", "rules", "definitions", "unsure"],
    "planner": ["source", "metric", "answer", "filters", "group_columns", "top_n", "refusal"],
    "analyst": ["status", "result"],
    "reviewer": ["verdict", "cause"],
    "writer": ["by"],
}


def meaning(agent: str, output: dict | None) -> dict | None:
    return {k: (output or {}).get(k) for k in MEANING[agent]} if output is not None else None


def changed_agents(new: dict, old: dict, qids: list[str]) -> list[str]:
    """Agents whose output changed in meaning for these questions, in order."""
    out = []
    for agent in AGENTS:
        for q in qids:
            a, b = (meaning(agent, x["questions"].get(q, {}).get("agents", {}).get(agent, {}).get("output"))
                    for x in (new, old))
            if a != b and agent not in out:
                out.append(agent)
    return out


def after(agent: str) -> list[str]:
    """The agents whose saved inputs go stale when `agent`'s outputs change."""
    return AGENTS[AGENTS.index(agent) + 1:]
