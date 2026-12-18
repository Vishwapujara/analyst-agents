"""The prompt builder (step 2.3, ADR-7): base prompt per agent + modules.

    base("analyst")                       prompts/analyst.md
    modules_for_question("Which customers spent the most?")
        -> ['use_sales_lines', 'revenue_is_net', ..., 'missing_customers']
    rules_text(names)                     the "Data rules:" section
    module("retry", reason="...")         prompts/modules/retry.md, filled in
    assemble(part, part, ...)             joined with blank lines

Where things live:
  - base prompts and generic modules (retry): text files in prompts/,
    versioned in git, so a prompt change shows up as a clean diff
  - data rules: data/dictionary.yaml, the single description of the data;
    a rule's tag says which questions it is for

Every prompt records the modules it used (the names), so a trace shows them (2.9).
"""

from functools import cache
from pathlib import Path

from data import dictionary
from rules import switch
from rules.classifier import classify

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"


@cache
def base(agent: str) -> str:
    path = PROMPTS_DIR / f"{agent}.md"
    if not path.exists():
        raise FileNotFoundError(f"no base prompt for {agent!r}: create {path}")
    return path.read_text().strip()


@cache
def _module_template(name: str) -> str:
    path = PROMPTS_DIR / "modules" / f"{name}.md"
    if not path.exists():
        raise FileNotFoundError(f"no prompt module {name!r}: create {path}")
    return path.read_text().strip()


def module(name: str, **values: str) -> str:
    """A generic module from prompts/modules/, with its {placeholders} filled in."""
    return _module_template(name).format(**values)


def all_rules() -> list[str]:
    return list(dictionary.load()["rules"])


def modules_for_tags(tags: list[str]) -> list[str]:
    """Every data rule whose tag is among `tags`, in dictionary order."""
    wanted = set(tags)
    return [name for name, r in dictionary.load()["rules"].items() if r["tag"] in wanted]


def modules_for_question(question: str, *, rules_on: bool | None = None) -> list[str]:
    """The data rules a question's prompt gets. Rules off: all of them."""
    rules_on = switch.enabled() if rules_on is None else rules_on
    if not rules_on:
        return all_rules()
    return modules_for_tags(classify(question).tags)


def rules_text(names: list[str]) -> str:
    known = dictionary.load()["rules"]
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ValueError(f"unknown rules {unknown}; see 'rules' in data/dictionary.yaml")
    if not names:
        return ""
    return "Data rules:\n" + "\n".join(f"- {' '.join(known[n]['text'].split())}" for n in names)


def assemble(*parts: str) -> str:
    return "\n\n".join(p.strip() for p in parts if p and p.strip())
