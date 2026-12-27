"""One switch for the whole rules layer (step 2.3), for the with/without
comparison in 2.10 (NFR-17: what the rules save is measured, not assumed).

    RULES=off uv run python -m evals.analyst_check

With rules off:
  - no question classifier and no early exit
  - no rule-based plans: the model Planner plans every question (2.10)
  - every data rule goes into every prompt (no selection by tags)
  - only essential checks run (e.g. "the code set `result`"), not the
    sanity checks ("not empty", "percentages 0-100", "columns exist")
  - no adapters between agents
"""

import os


def enabled() -> bool:
    return os.environ.get("RULES", "on").strip().lower() not in ("off", "0", "false", "no")
