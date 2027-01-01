# Development guide

Ask a business question about the Online Retail II data; agents plan, write and
check the analysis, and return a report. Design: `docs/design.md`; plan:
`docs/build-plan.md`.

## Setup

```bash
brew install uv           # once
uv sync                   # creates .venv with the pinned dependencies
uv run python -m data.build   # download + build the Parquet tables and views (~30 s)
uv run pytest                 # data checks, dictionary, eval set (81 tests)
uv run python -m evals.gold   # recompute gold answers (only after data or rule changes)
```

## Data (Phase 1)

| File (`data/parquet/`) | One row per | Notes |
|---|---|---|
| `orders` | invoice | `invoice_type`: sale / cancellation (C) / adjustment (A) |
| `order_lines` | invoice line | `line_amount` = quantity × unit_price; exact duplicate lines removed |
| `products` | stock code | `is_product` false for postage, fees, vouchers, manual, tests |
| `customers` | customer ID | main `country`, first/last invoice date |
| `sales_lines` | real sale of a real product | view in `data/sales_lines.sql`; `revenue` here is **gross** |
| `return_lines` | returned product line | view in `data/return_lines.sql`; positive amounts |

**Revenue means net:** `sales_lines.revenue − return_lines.returns_value`, and reports show gross, returns and net (ADR-10).

`data/dictionary.yaml` describes every table, column and data rule, plus the
unanswerable topics and the approved definitions. Agents read it to understand
the data; the rules layer reads it to check them.

## Eval set

`evals/questions.yaml`: 30 tagged questions (sales, customers, returns, dates,
unanswerable), including traps. `evals/gold.py` computes the correct answers
into `evals/gold_answers.json`; tests recompute the key ones in SQL.

## Model layer (Phase 2, step 2.0)

Every agent calls a model through `agents.model_layer.complete(agent, messages)`.
Which provider and model each agent uses is set in `config/models.yaml`, by
profile (`MODEL_PROFILE=local|fast|eval`); keys go in `.env` (see `.env.example`).
Every call is logged with provider, model, tokens, cost and time. Tests replay
recorded responses and never call a real model.

## Sandbox (Phase 2, step 2.1)

`mcp_servers/sandbox/` runs the Analyst's pandas code in a separate process
with a 30 s time limit, 1 GB memory limit, an output limit and no environment
variables; on macOS, `sandbox-exec` also blocks the network, writes outside a
temporary folder, and reads of the project (except the data) and secret folders.
It's offered as an MCP server: `uv run python -m mcp_servers.sandbox.server`.
In the code: `pd`, `np`, `load_table(name)`, `TABLES`; set `result` to return data.
Locally this is not a security boundary; the sandbox Lambda is (ADR-5).

## Analyst agent (Phase 2, step 2.2)

`agents/analyst/` turns a question and a plan into pandas code, runs it in the
sandbox, and fixes it when it fails: at most 3 fixes, each told the kind of
problem (bug, too heavy, no code block) and given only the latest code, the
trimmed error and one line per earlier error (the context budget). After-checks
reject impossible results (empty, all zero, negative totals, percentages
outside 0–100). Until the Planner exists, it is measured on hand-written plans:

    ollama serve                              # in another terminal
    uv run python -m evals.analyst_check      # accuracy and tokens per question

## Rules layer (Phase 2, step 2.3)

`rules/` is all the plain code around the agents (no model): a **question
classifier** and **early exit** (`classifier.py`, keywords from the data
dictionary, whole words only), a **prompt builder** (`prompts.py`, base prompts
in `prompts/`, data rules picked by the question's tags), a **checks framework**
(`checks.py`: one shape, each agent its own before/after lists, every result
recorded), a **column check** that reads code without running it (`columns.py`),
and **adapters** that make only certain changes between agents (`adapters.py`:
"UK" → `United Kingdom`, "2011" → 2011-01-01 to 2011-12-09). Anything needing a
guess goes back to the agent. Switch it all off with `RULES=off`:

    uv run python -m evals.analyst_check --modules classifier
    RULES=off uv run python -m evals.analyst_check --modules classifier


## Retriever and catalog search (Phase 2, step 2.4)

`agents/retriever/` picks the tables, data rules and candidate definitions a
question needs, **with no model** (design.md ADR-11): tables from the data rules
whose keywords match, definitions from **catalog search** (`mcp_servers/catalog/`,
BM25 written by hand over one document per table, column, rule and definition),
and "unsure" flags when nothing matched. An after-check confirms every name it
returns exists in the dictionary. The catalog is also an MCP server
(`search_catalog`, `describe_table`) for any model-based agent.

    uv run python -m evals.retriever_check            # 26 eval + 18 tricky questions, 0 tokens
    uv run python -m mcp_servers.catalog.server       # the MCP server (stdio)

Measured: every needed table on all 26 answerable eval questions; 10 of 18
tricky phrasings (`evals/retriever_tricky.yaml`), with the misses explained in ADR-11.

## CI

GitHub Actions runs `pytest` on every pull request and every push to main
(`.github/workflows/tests.yml`). Data files are never committed, so tests
marked `needs_data` (`tests/markers.py`) are skipped there and run locally.

## Planner (Phase 2, step 2.5)

Plans come from rules where they can (design.md ADR-12). `data/dictionary.yaml`
has a **semantic layer** (`metrics`): each approved metric with keywords and a
fixed recipe (revenue = gross − returns, same filters on both). The rule-based
planner (`agents/planner/`) turns a question into metric + grouping + top N +
filters (through the adapters) and fills in the recipe; when it is unsure, a
model Planner (gpt-oss-120b on Groq's free tier: put `GROQ_API_KEY` in `.env`)
writes the plan in the same format, checked the same way.

    uv run python -m evals.analyst_check --plan rules   # Analyst with rule-based plans
    uv run python -m evals.analyst_check --plan none    # Analyst with no plan, for comparison
    uv run python -m evals.planner_check                # the model Planner on what the rules can't plan

## End to end (Phase 2, step 2.5)

`agents/pipeline.py` has `answer(question)`: classify → retrieve → plan → Analyst
→ sandbox, ending as done, can't answer, or failed, with a trace of every stage.
The first end-to-end eval scores all 30 questions against the gold answers:

    uv run python -m evals.e2e_check          # needs Ollama, and GROQ_API_KEY for the Planner

First result: 27/30 (all 4 refusals right, no answerable question refused). The
misses were the 7B Analyst's code with a correct plan.

## Reviewer (Phase 2, step 2.6)

Every answer is reviewed before anyone sees it (design.md ADR-13). Rules first
check the result against the plan (net = gross − returns, the plan's filters
hold, every customer and country is real); then a different, stronger model
(gpt-oss-120b on Groq) reads question, plan, code and result. A reject names its
cause: a plan problem goes back to the Planner, an analysis problem to a fresh
Analyst, at most 2 send-backs in total, then the answer fails instead of being
shown unchecked.

    uv run python -m evals.reviewer_check           # the exam, rules only (free)
    uv run python -m evals.reviewer_check --model   # with the Reviewer model (~40 calls)

The exam (`evals/reviewer_cases.yaml`) has correct analyses, real wrong ones and
planted bugs, plus held-out cases written after tuning: 23/23 bad analyses
caught, 1/27 good ones wrongly rejected.

## Writer and reports (Phase 2, step 2.7)

Every approved answer becomes a report (design.md ADR-14): the answer in one or
two sentences, the result table, a chart, how it was calculated, definitions,
assumptions and limitations, and the code. Code fills the template and draws
the chart; the sentence comes from a template, or from a model only when the
template can't write it. Every number in the text is checked against the
result: a report never states a number that no code computed. Reports are saved
by the storage MCP server under `reports/<run_id>/` (not committed).

    uv run python -m evals.writer_check            # reports for the exam's correct answers
    uv run python -m mcp_servers.storage.server    # the storage tools over MCP


## Run limits and status (Phase 2, step 2.8)

Every run has a hard end (design.md ADR-15): at most **25 model calls, 40,000
tokens and 10 minutes**, checked before every model call and code run. A run
that hits one ends as failed, with the limit named. Status updates say what a
run is doing as it happens:

    uv run python -m agents.pipeline "What was total revenue in the UK in 2011?"

## Tracing (Phase 2, step 2.9)

Each run is one OpenTelemetry trace (ADR-16): a span per stage, model call and
code run, with tokens, cost, question tags, prompt modules and every rule check.
Off unless switched on; locally the traces go to Jaeger in Docker:

    docker compose -f observability/docker-compose.yml up -d    # UI: http://localhost:16686
    uv run python -m agents.pipeline --trace "Which customer spent the most?"

## Eval runner (Phase 2, step 2.10)

All 30 questions, scored on accuracy, time and cost, with the rules layer on,
off, or both (ADR-17). Cost is shown as charged and at the paid eval model's price.

    uv run python -m evals.e2e_check                          # rules on (Ollama + Groq)
    uv run python -m evals.e2e_check --rules both --profile compare   # the comparison

## Per-agent tests (Phase 2, step 2.11)

Every eval records each agent's input and output per question; the baseline is
`evals/baseline/rules-on.json` (ADR-18). One agent can then be tested on its own,
by replaying its saved inputs, and scored against the gold answers:

    uv run python -m evals.which_tests                    # which tests this change needs
    uv run python -m evals.agent_check --agent analyst    # replay one agent
    uv run python -m evals.e2e_check --smoke              # 5 questions, one per path
    uv run python -m evals.agent_check --promote runs/eval-.../baseline-rules-on.json

## Infrastructure (Phase 3)

All AWS resources are Terraform, in `infra/` (us-east-1):

    infra/bootstrap/       account-wide, applied once: the budget and the state bucket (local state)
    infra/modules/         storage (data + reports buckets), runs_table (DynamoDB), iam (roles + key slot)
    infra/envs/dev, prod   call the modules; each keeps its own state in S3

Sign in (short-lived, no access keys), then build or remove an environment:

    aws login --profile analyst-dev && export AWS_PROFILE=analyst-dev
    terraform -chdir=infra/envs/dev apply      # or destroy
    infra/scripts/upload_data.sh dev           # the data isn't Terraform: upload after a rebuild

The model keys are set with the CLI only (Terraform doesn't manage them, so they never reach its state).
They survive `terraform destroy`; set them once per environment and provider (`groq`, `openrouter`):

    read -s "KEY?Paste the key (hidden): "; echo
    aws ssm put-parameter --name /analyst-agents/dev/groq-api-key --type SecureString --overwrite --value "$KEY"; unset KEY

The budget's email goes in `infra/bootstrap/local.auto.tfvars` (git-ignored): `alert_email = "..."`.
Decisions: ADR-19 (encryption), ADR-20 (runs table), ADR-21 (roles and the key).

## The cloud pipeline (Phase 4)

Deploy (build the image, push it, apply), from the repo root:

    aws login --profile analyst-dev && export AWS_PROFILE=analyst-dev
    infra/scripts/deploy.sh dev

Ask a question (the API key is read into a variable, never printed):

    URL=$(terraform -chdir=infra/envs/dev output -raw api_url)
    KEY=$(aws apigateway get-api-key --api-key $(terraform -chdir=infra/envs/dev output -raw api_key_id) --include-value --query value --output text)
    curl -s -X POST $URL -H "x-api-key: $KEY" -d '{"question": "What was total revenue in the UK in 2011?"}'
    curl -s $URL/<run_id> -H "x-api-key: $KEY"      # status; when done, a report link valid for an hour

Every agent runs on Groq's free tier in the cloud (`MODEL_PROFILE=cloud`); the key is in SSM
(`/analyst-agents/dev/groq-api-key`).

Reliability (Phase 4 Part B, ADR-22): runs are claimed with a lease (`services/runs.py`),
a sweeper requeues crashed runs every minute, and retries resume from checkpoints.
Repeat questions are answered from a 7-day cache (ADR-23). The cloud failure tests:

    AWS_PROFILE=analyst-dev uv run python infra/scripts/break_it.py dev     # dev only

