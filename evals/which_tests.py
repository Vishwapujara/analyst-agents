"""Which tests to run for a change (step 2.11): from the files changed.

    uv run python -m evals.which_tests              # changes against main (committed or not)
    uv run python -m evals.which_tests --base HEAD  # only what isn't committed

The rule (build plan 2.11), cheapest that still catches the breakage:
  - always: pytest (free, ~20 s)
  - one agent changed (its code or prompt): that agent's replay check
    (evals/agent_check.py) **plus the 5-question smoke test** end to end,
    which catches a change that breaks the agents after it
  - several agents, the rules, the data dictionary, the model config, the
    model layer or the orchestrator changed: the full eval (all 30 questions)
  - docs, tests, evals or tracing only: pytest alone (answers can't change)
"""

import argparse
import subprocess

AGENT_PATHS = {
    "retriever": ["agents/retriever/", "mcp_servers/catalog/"],
    "planner": ["agents/planner/", "prompts/planner.md"],
    "analyst": ["agents/analyst/", "prompts/analyst.md", "prompts/modules/", "mcp_servers/sandbox/"],
    "reviewer": ["agents/reviewer/", "prompts/reviewer.md"],
    "writer": ["agents/writer/", "prompts/writer.md", "mcp_servers/storage/"],
}
# Changes every agent's input or behavior at once
FULL_EVAL_PATHS = ["rules/", "data/dictionary.yaml", "config/models.yaml", "agents/model_layer/",
                   "agents/pipeline.py", "agents/limits.py", "data/"]

PYTEST = "uv run pytest -q"
SMOKE = "uv run python -m evals.e2e_check --smoke"
FULL = "uv run python -m evals.e2e_check"


def agent_of(path: str) -> str | None:
    return next((a for a, ps in AGENT_PATHS.items() if any(path.startswith(p) for p in ps)), None)


def plan_tests(paths: list[str]) -> tuple[list[str], str]:
    """(commands, why) for a list of changed file paths."""
    if not paths:
        return [], "nothing changed"
    full = sorted(p for p in paths if any(p.startswith(f) for f in FULL_EVAL_PATHS))
    agents = sorted({a for p in paths if (a := agent_of(p))})
    if full:
        return [PYTEST, FULL], f"{', '.join(full[:3])} changed: every agent may answer differently"
    if len(agents) > 1:
        return [PYTEST, FULL], f"{len(agents)} agents changed ({', '.join(agents)})"
    if agents:
        return ([PYTEST, f"uv run python -m evals.agent_check --agent {agents[0]}", SMOKE],
                f"only the {agents[0]} changed: its replay check, then the smoke test for the agents after it")
    return [PYTEST], "no agent, rule or config changed: answers can't change"


def changed_files(base: str) -> list[str]:
    def git(*args):
        return subprocess.run(["git", *args], capture_output=True, text=True).stdout.split()
    committed = git("diff", "--name-only", f"{base}...HEAD") if base != "HEAD" else []
    return sorted(set(committed + git("diff", "--name-only", "HEAD") + git(
        "ls-files", "--others", "--exclude-standard")))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="main")
    args = ap.parse_args()
    paths = changed_files(args.base)
    commands, why = plan_tests(paths)
    print(f"{len(paths)} files changed against {args.base}: {why}\n")
    for c in commands:
        print(f"  {c}")


if __name__ == "__main__":
    main()
