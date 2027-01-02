# analyst-agents

**Ask a business question in plain English; a team of AI agents plans the analysis, writes and runs the code in a locked-down sandbox, checks the result, and returns a report with every number verified.** It runs serverless on AWS, with a queue, crash recovery, tracing, alarms, and a CI/CD pipeline with a canary release and an accuracy gate.

> *"What was total revenue in the UK in 2011?"* → **"Net revenue in the United Kingdom in 2011 was £7,590,460.61 (£8,019,210.82 gross sales minus £428,750.21 returns)."**, plus a report with the result table, a chart where one fits, the method, the assumptions and the code that produced it. *(A real answer from the production deployment, 21.5 s, checked against the gold answer.)*

**Live demo:** https://d3peck2u2kv88d.cloudfront.net/ (sign up with an email; 3 new questions a day, since it runs on a free model tier).

The data is [Online Retail II](https://archive.ics.uci.edu/dataset/502/online+retail+ii) (UCI): about 1M invoice lines from a UK online retailer, 2009–2011.

## Architecture

```mermaid
flowchart LR
    U[Browser or client] -->|/web + Cognito token<br/>or /runs + API key| API[API Gateway<br/>+ api Lambda]
    U -.->|loads the app, signs in| W[Web app: CloudFront + S3<br/>sign-in: Cognito]
    API -->|cache hit| U
    API -->|run record| DDB[(DynamoDB<br/>runs + cache)]
    API --> Q[SQS queue] --> O[Orchestrator Lambda<br/>live alias, canary]
    Q -.->|3 failed receives| DLQ[Dead-letter queue]
    O -->|claim, lease, checkpoints| DDB
    O -->|model calls| M[LLM provider<br/>Groq / OpenRouter]
    O -->|IAM-signed invoke| S[Sandbox Lambda<br/>private VPC, no internet]
    S -->|gateway endpoint, read-only| D[(S3 data)]
    O -->|SigV4 MCP over HTTP| C[Catalog MCP server]
    O -->|SigV4 MCP over HTTP| ST[Storage MCP server] --> R[(S3 reports)]
    SW[Sweeper, every minute] -->|requeue expired leases| Q
    O & S & C & ST -->|OTLP spans| X[X-Ray / CloudWatch<br/>metrics, alarms, dashboard]
```

**Inside one run** (the orchestrator, `orchestrator/`):

1. **Rules first** (`rules/`). A classifier tags the question. Clearly unanswerable questions ("profit margin": there are no costs in the data) stop here, with **0 model calls**.
2. **Retriever** (`agents/retriever/`): finds the tables and definitions through the catalog MCP server (rules + search, no model).
3. **Planner** (`agents/planner/`): a plan from a semantic layer of approved metric definitions. A model is used **only when the rules are unsure**.
4. **Analyst** (`agents/analyst/`): the model writes pandas code, which runs in the **sandbox**. Checks run before it (do the columns exist?) and after it (is the result's shape right?).
5. **Reviewer** (`agents/reviewer/`): **rule checks on the result first** (do net, gross and returns add up? does "top 5" give 5 rows? do the filters hold?), then a second model. A rejection is sent back to the agent that caused it, with the reason.
6. **Writer** (`agents/writer/`): the answer sentence comes from a template where possible. **Every number in the report is checked** against the result.

Each stage writes a checkpoint, so a crashed run resumes where it stopped instead of starting over.

## Web app

React + TypeScript (`web/`), on CloudFront with a private S3 bucket. Sign-in through Cognito; anyone can sign up with a verified email.
- **Ask:** example questions, then a live page for the run: a 7-step timeline, the answer, the report with its chart, and the run's details.
- **History** of your questions, and **"What can I ask?"** (the tables and example questions).
- **Ops**, for admins: alarms, queue and dead-letter depth, the live release and canary, the latest nightly evaluation, and the last 24 h of runs with p50/p95 and trace links.
- **Limits:** 3 new questions per person a day and 15 for the whole site, because Groq's free tier allows 100 model requests a day. Answers from the cache and questions the rules turn away don't count.

The site ships in the same deploy as the backend: dev gets it after the canary and the accuracy gate, and prod gets the same build after approval.

## Results (all measured; details in [`docs/build-log.md`](docs/build-log.md))

**Accuracy and the rules layer** (30-question eval set with gold answers, `evals/`):
- **23–28 of 30** correct across runs.
- **Rules on vs off:** 23 vs 22 correct, **0 vs 4 wrong answers approved**, and **43% lower cost** with the rules on.

**Reliability, broken on purpose** (`infra/scripts/break_it.py`):
- **Duplicate delivery:** one claim and one skip. The work never runs twice.
- **Worker crashes on every attempt:** after 3 attempts the run is marked failed ("the worker stopped responding on attempt 3 of 3"). It never hangs.
- **Resume after a crash:** 1 model call and **446 tokens**, instead of 4 calls and 6,473 tokens for a fresh run.
- **Poison message:** in the dead-letter queue within **31 s**.
- **Rate limits:** 4 runs at once on a free tier caused 16 rate-limit retries, all absorbed by backoff with jitter. All done.
- **Answer cache:** **12.2 s → 0.16 s** for a repeated question (different case and spacing).

**Isolation** (`infra/scripts/sandbox_checks.py`):
- The sandbox can't reach the internet, by name or by IP address.
- With its own credentials stolen from `/proc`, code can read the data, but writes are denied, and SSM and STS are unreachable.
- Cold start **3.2 s**, warm 0.92 s.

**Observability:**
- One run produces **18 spans** across the orchestrator, sandbox and MCP servers, all under one trace ID.
- Each run stores a time breakdown: queue, model, sandbox start-up, sandbox work, retrieval, rule checks. It found a real cost straight away: a cold sandbox's first `import pandas` takes ~19 s.

**Releases** (`.github/workflows/`, `infra/scripts/canary.py`, `gate.py`, `promote.sh`):
- A merge deploys by itself: build → dev → canary (a pre-traffic check on a real question, then 10% of runs, then promote or roll back) → accuracy gate (5/5 required) → prod gets **the same image digest** → prod canary.
- A deliberately broken version failed the pre-traffic check and never received traffic.
- A field rename over three releases (expand → migrate → contract, 51 records backfilled), and releases and rollbacks **in the middle of running work**: every run finished.

**Cost:** about **$0.0005 per question** on OpenRouter (20 questions cost $0.0106). $0 on Groq's free tier, which both environments use.

## Design decisions

27 decision records live in [`docs/design.md`](docs/design.md). The ones that shape the system most:

| | Decision | Why |
|---|---|---|
| ADR-1 | A queue between the API and the work | Runs take 10–60 s; the API answers in milliseconds, and bursts wait in the queue |
| ADR-5, 24 | The sandbox is its own Lambda in a VPC with no internet | Model-written code is untrusted; even stolen credentials can only read the data |
| ADR-6, 12, 13 | Rules around every LLM agent; a model only where rules are unsure | Cheaper and more accurate: 0 vs 4 wrong answers approved |
| ADR-22 | Claim, lease, fencing token, sweeper, checkpoints | At-least-once delivery without double work or stuck runs |
| ADR-25 | MCP servers as stateless HTTP behind IAM-only function URLs | Tools as separate services, each with its own least-privilege role |
| ADR-26 | Monitoring inside the free allowance | 10 custom metrics, 6 alarms, spans to X-Ray by OTLP |
| ADR-27 | A hand-written canary and an accuracy gate | CodeDeploy isn't in AWS's free plan; the gate checks answers, not just errors |

Security: [`docs/security-review.md`](docs/security-review.md), checked against the live account. Model keys live only in SSM, CI uses OIDC (no stored AWS keys), and every role names its exact resources.

## Tech

Python 3.13, pandas, DuckDB · AWS Lambda (container images, arm64), SQS, DynamoDB, S3, API Gateway, VPC endpoints, X-Ray, CloudWatch, SNS, EventBridge Scheduler, CloudFront, Cognito · Terraform (10 modules, dev and prod) · MCP (Streamable HTTP) · OpenTelemetry · React, TypeScript, Vite, TanStack Query · GitHub Actions with OIDC · `gpt-oss-120b` on Groq / OpenRouter, Ollama locally.

**Size:** ~9,450 lines of Python, ~2,800 lines of Terraform, ~1,750 lines of TypeScript, **822 Python tests + 11 web tests** (unit tests replay recorded model responses; they never make real calls).

## Run it

Locally, with the [development guide](docs/development.md):

```bash
uv sync
uv run python -m data.build      # download the data, build the Parquet tables
uv run pytest                    # 822 tests, no network needed
cd web && npm ci && npm test     # the web app's tests; `npm run dev` serves it locally
```

In AWS: the Terraform roots are `infra/bootstrap` (state bucket, budget), `infra/ci` (GitHub OIDC roles) and `infra/envs/{dev,prod}`. The first deployment is `infra/scripts/deploy.sh dev`; after that, every merge to `main` deploys through `.github/workflows/deploy.yml`.

## What's not built

- **No custom domain.** The site uses its CloudFront address.
- **No large load test.** Phase 8's stress test was skipped: on the free model tier (100 requests a day) it would measure the provider's limits, not the design. The AWS account's limit of 10 concurrent functions is also known.
- **Not on Bedrock.** The plan allowed it; the free tiers of Groq and OpenRouter were enough.
- **The accuracy gate isn't tiered.** It always runs the same 5 questions (ADR-27).

## How it was built

In phases, from requirements to production: [`docs/build-plan.md`](docs/build-plan.md). Every step, including the mistakes and what they taught, is in [`docs/build-log.md`](docs/build-log.md).
