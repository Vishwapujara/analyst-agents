"""The Writer (step 2.7): the answer sentence, then the report.

    report, w = write(ReportInput(...))
    w.sentence_by     'template' | 'model' | 'fallback'
    w.dropped_notes   Reviewer notes left out because they had numbers no code produced

The sentence comes from the template when it can (sentence.py, 0 tokens);
otherwise from a model, whose every number is checked (number_check.py,
NFR-1). A failed check gets ONE retry with the numbers named; a second
failure falls back to a sentence with no numbers, so a report never states a
number that no code computed.

The Reviewer's notes are model text too: a note with an unsupported number
("~22% of lines") is left out of the report.
"""

import re
from dataclasses import dataclass, field
from typing import Callable

from agents.analyst.prompt import summarize_result
from agents.model_layer import ModelResponse, complete
from agents.writer.number_check import unsupported
from agents.writer.report import Report, ReportInput, build_report
from agents.writer.sentence import template_sentence
from rules import prompts

MAX_RETRIES = 1
FALLBACK = "The answer is in the table below."
MAX_SENTENCES = 3
LIST_OR_MARKDOWN = re.compile(r"(^|\n)\s*(\d+[.)]|[-*•]|#+)\s|\*\*", re.MULTILINE)


def form_problem(text: str) -> str | None:
    """Checked BEFORE the numbers: a list's "1. 2. 3." would otherwise be
    reported as unsupported numbers, and the retry would fix the wrong thing
    (2.7: qwen sent the same list twice)."""
    if not text.strip():
        return "the reply was empty"
    if LIST_OR_MARKDOWN.search(text):
        return ("the reply is a list or uses markdown; write one or two plain sentences "
                "(name the top items in a sentence, the table shows the rest)")
    if len(re.findall(r"[.!?](\s|$)", text.strip())) > MAX_SENTENCES:
        return "the reply is too long; write one or two sentences"
    return None


@dataclass
class Writing:
    sentence_by: str = "template"          # template | model | fallback
    problems: list[str] = field(default_factory=list)
    dropped_notes: list[str] = field(default_factory=list)
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


def user_prompt(inp: ReportInput) -> str:
    p = inp.plan
    parts = [f"Question: {inp.question}", "How it was calculated:\n" + "\n".join(f"- {s}" for s in p.steps),
             summarize_result(inp.result)]
    if p.assumptions:
        parts.append("Assumptions: " + "; ".join(p.assumptions))
    return "\n\n".join(parts)


def _clean(text: str) -> str:
    return " ".join(text.strip().strip('"').split())


def model_sentence(inp: ReportInput, w: Writing, *, model: Callable[..., ModelResponse],
                   profile: str | None, run_id: str | None) -> str:
    messages = [{"role": "system", "content": prompts.base("writer")},
                {"role": "user", "content": user_prompt(inp)}]
    for attempt in range(MAX_RETRIES + 1):
        response = model("writer", messages, profile=profile, run_id=run_id, step=f"write-{attempt + 1}")
        w.calls += 1
        w.input_tokens += response.input_tokens
        w.output_tokens += response.output_tokens
        problem = form_problem(response.text)
        text = _clean(response.text)
        if problem is None:
            bad = unsupported(text, inp.plan, inp.result, inp.question)
            if not bad:
                w.sentence_by = "model"
                return text
            problem = (f"these numbers are not in the result: {', '.join(bad)}. Use only numbers "
                       "that appear in the result, or no numbers")
        w.problems.append(problem)
        messages = messages[:2] + [{"role": "assistant", "content": response.text},
                                   {"role": "user", "content": f"Not usable: {problem}. "
                                    "Reply with the sentences only."}]
    w.sentence_by = "fallback"
    return FALLBACK


def write(inp: ReportInput, *, model: Callable[..., ModelResponse] = complete,
          profile: str | None = None, run_id: str | None = None) -> tuple[Report, Writing]:
    w = Writing()
    kept = []
    for note in inp.notes:
        (w.dropped_notes if unsupported(note, inp.plan, inp.result, inp.question) else kept).append(note)
    inp = ReportInput(inp.question, inp.plan, inp.code, inp.result, kept, inp.run)
    sentence = template_sentence(inp.plan, inp.result)
    if sentence is None:
        sentence = model_sentence(inp, w, model=model, profile=profile, run_id=run_id)
    return build_report(inp, sentence), w
