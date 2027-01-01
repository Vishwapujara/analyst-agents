# Build plan, step by step

**How we'll work through it:** one phase at a time, in five stages. We move on only when you say so.

1. **Briefing (before the phase):** what the phase is about, why it exists, what you'll learn, and the instincts to build: the questions an experienced engineer asks at this point.
2. **Your questions:** you ask anything until the phase makes sense *before* writing code.
3. **Build:** you build the steps. For each step: why it exists → build it → check it works.
4. **Hit a block → learn:** when something breaks or doesn't make sense, we stop and read the concept that explains it. You ask questions, and I explain until you understand *why* it happened.
5. **Fix it properly:** fix it using the concept, then write down the debugging story (what broke, why, the fix). These become your interview stories.

**For every step, a skill card** (added Dec 18, 2026): each step builds a skill, and it's named and explained in six points:
1. **What it is:** in plain words, with one small example (e.g., Jaeger → a sample trace).
2. **Why we need it:** tied to this project, not in general.
3. **When it's useful:** the situations where you'd reach for it.
4. **The instinct:** one question to ask yourself every time (e.g., "What is one row?", "If it's slow, how will I know which step?").
5. **Interview angle:** how it comes up in interviews, and an answer built from your own project.
6. **Alternatives:** what else you could use and why we didn't, briefly.

At the end of each phase: a short recap of the concepts and the interview angle.

**Timeline:** about **18 weeks at 5–10 hours a week**, from now to around **mid-April 2027**. That still finishes before your Free plan ends (6 months from when you opened the account, so around late April). You can check the exact credit expiry date on the Billing → Credits page. *(One week was added to Phase 2 for the rules layer, and one to Phase 4 for the system design and distributed systems additions.)*

**What this project is for:**
1. **Built from scratch, end to end:** design → data → build → cloud → deployment → monitoring → scaling, all by you. Frameworks only for well-understood plumbing; the orchestrator, rules, eval runner and breakdown are your own code.
2. **Learn system design** concepts that the project actually needs.
3. **Learn cloud (AWS) in depth**, and **distributed systems** in practice.

**How to learn the theory:** build → hit the problem → read the concept that explains it → fix it properly. Each phase has a **Study** line saying what to read then. The **concepts map** at the end lists every concept and where you learn it.

**The order, and why:** design first → data → **everything working locally** (free, and fast to change) → then the cloud, one layer at a time.

**The core design principle:**
> **Code controls the flow, rules shape and check every step, and LLMs do only the parts that truly need language understanding.**

Every agent is still an LLM, but each one is wrapped like this:

```
rules (prepare input + choose prompt modules) → LLM agent → rules (check output)
```

Items marked **[NEW]** were added for the rules layer.

---

## Phase 0: Design (weeks 1–2)
**Goal:** know *why* every part exists before building any of it.

| Step | What you do | Output |
|---|---|---|
| 0.1 | **Requirements:** functional and non-functional | A requirements list |
| 0.2 | **Estimates:** time per run, model calls, data size, cost per question. **[NEW]** Also estimate how many LLM calls and tokens the rules should save (early exits, smaller prompts, fewer retries) | Rough numbers |
| 0.3 | **The main flow:** request → plan → data → code → review → report. **[NEW]** Show the rule checks before and after each agent, and where a run can exit early | A flow diagram |
| 0.4 | **Exercise 1:** break the one-server design, and match each problem to a requirement | The list of components, each with a reason |
| 0.5 | **Failures, security, cost, monitoring, scaling.** **[NEW]** Plus a **distributed systems** section: every failure mode (lost message, duplicate message, timeout, partial failure, stale read) and how it's handled. Plus a **risks and mitigations** table (e.g. Bedrock throttling, accuracy stalls, credits running out) | One short section each |
| 0.6 | **Decision records:** why a queue, why DynamoDB, why serverless, why Strands, why this sandbox design, **[NEW]** why rules around LLM agents, **[NEW]** why prompts assembled from modules, **[NEW]** serverless here vs. containers (ECS) in the Incident Pipeline | Eight short decision records |
| 0.7 | **[NEW] Principles** ("what we hold to"): e.g. *numbers come from code, never the model; every assumption is shown; refuse rather than guess*. Start a **dead ideas** list (rejected options and why) and keep adding to it all project | A short list in `design.md` |

**Done when:** you can explain every box in the architecture diagram, and the requirement that put it there.
**Concepts:** system design, trade-offs.
**Study:** the system design interview flow (requirements → estimates → design → deep dives → trade-offs); *DDIA* ch. 1 (reliability, scalability, maintainability).

---

## Phase 1: The data (weeks 2–3)
**Goal:** clean, well-described data, plus **correct answers to check the agents against**.

| Step | What you do |
|---|---|
| 1.1 | Set up the repository: Python with `uv`, `pytest`, and the folder structure (below) |
| 1.2 | Download Online Retail II and convert it to **Parquet** |
| 1.3 | Build the 4 tables: `orders`, `order_lines`, `products`, `customers` |
| 1.4 | **[NEW]** Build a **`sales_lines` view** that already excludes cancellations and non-product rows. The Analyst uses it for sales questions, so it can't forget those rules |
| 1.5 | Write the **data dictionary**: what each column means, plus the data rules (cancellations, returns, missing customers, non-products). **[NEW]** Keep it **machine-readable** (e.g. YAML): tables, columns, types, rules, and the keywords that point to each rule. The rules layer reads from it (column-existence checks, keyword matching) |
| 1.6 | Write **data checks**: totals add up, no duplicate invoices, cancellations flagged correctly, **[NEW]** `sales_lines` totals match the filtered base tables |
| 1.7 | Write the **30 test questions**, and calculate the correct answers **with your own code**. Include tricky ones and ones that can't be answered. **[NEW]** Tag each question with its type(s) (sales, customers, returns, dates, unanswerable), so you can test the question classifier too |

**Done when:** `pytest` passes, and you have 30 tagged questions with verified answers.
**Concepts:** data modeling, data quality, evaluation design.

---

## Phase 2: Agents, rules and MCP, locally (weeks 3–7)
**Goal:** the whole system working **on your laptop**.

| Step | What you do |
|---|---|
| 2.0 | **[NEW] Model layer (NFR-23):** one interface every agent calls; which provider and model each agent uses is set in **config**, not code. Providers: **Ollama** (laptop, free), **Groq** free tier (fast tests), **OpenRouter** `gpt-oss-120b` (evals, from the $3 credit, **key spending limit $2**, provider pinned), **Bedrock** (cloud phases, AWS credits). Every call records provider, model, tokens and cost. Unit tests use **recorded responses**, never real calls. Check first whether Strands supports these providers; if not, the model layer is your own thin wrapper |
| 2.1 | **Sandbox MCP server:** runs Python on the data, with time and memory limits, returns output and errors |
| 2.2 | **Analyst agent** (through the model layer) using the sandbox, including the fix-the-error loop. Get this pair working first. **[NEW]** After-checks: output not empty, values in sane ranges (no negative revenue, percentages 0–100), retry limit. **[NEW] Context budget:** in the fix-the-error loop, send only the **latest** code and error plus a one-line list of earlier errors (no snowballing history); trim sandbox output (last ~10 lines of a traceback; shape + first 20 rows of a result, with the full output saved for the Reviewer and Writer); use **low reasoning effort** on fix calls. **Tell the Analyst the kind of error:** a bug (wrong column, syntax, empty result → fix the code) or too heavy (timeout, out of memory → use a lighter approach, e.g. aggregate first). Measure tokens per call and keep every call under the provider's tokens-per-minute limit. Check with the eval that accuracy holds (tokens and accuracy side by side) |
| 2.3 | **[NEW] The rules layer:** all the plain code around the agents. Four jobs: **gatekeeper** (stop work that shouldn't happen), **briefing** (give each agent what it needs), **inspector** (check each agent's output before the next one trusts it), **adapter** (reshape one agent's output into the next one's input). <br>• **Question classifier** (rules, not an LLM) that tags a question as sales / customers / returns / dates / possibly unanswerable, using the dictionary's keywords. **Tags combine**, e.g. "which customers spent the most?" is both customers and sales. Scored on the 30 tagged eval questions plus tricky phrasings ("cost the most", "internet", "unsold") <br>• **Early exit** for *clearly* unanswerable questions (profit, margin → no cost data), 0 model calls; leans towards *not* refusing <br>• **Prompt module library:** a base prompt per agent plus modules (sales → "use `sales_lines`"; customers → "exclude and report missing IDs"; dates → "data covers Dec 2009 – Dec 2011"; retry → "previous attempt was rejected because: {reason}") <br>• **Prompt builder** that assembles base + chosen modules and records which modules it used <br>• **A checks framework that defines the shape, not the rules:** every check takes an input, returns pass/fail with a message and is recorded; **each agent declares its own before and after lists** (shared pieces, e.g. "valid structure", are reused). The Analyst's 2.2 checks move into it, plus **"columns used exist?" before running**. The other agents' checks arrive with each agent (2.4–2.7) <br>• **Adapters between agents:** only changes that are **certain and keep the meaning**, done in code and recorded (country "UK" → `'United Kingdom'`; "2011" → 2011-01-01 to 2011-12-09, December partial; add column types from the dictionary). Anything that needs a **guess** (an unapproved definition, a column named `Price`) is **sent back** to the agent with the reason, never silently fixed <br>• **A switch to turn the rules off**, for the with/without comparison in 2.10 <br>• Unit tests for all of it |
| 2.4 | **Catalog-search MCP server** (BM25 over the data dictionary) + the **Retriever**. **[NEW]** Before: keyword pre-selection of likely tables. After: every table and column it returns **actually exists** in the dictionary (catches invented columns). **Built Dec 18, 2026 as rules + search, no model** (design.md ADR-11): measured first against 26 eval questions and 18 tricky phrasings written before the code; a model would have cost ~6,500 tokens a question for at most 4 of 18 tricky cases. It runs **before** the Planner, which gets its unsure flags |
| 2.4b | **[NEW] Basic CI, moved forward from 7.1 (Dec 19, 2026):** `pytest` on every pull request and push to main with GitHub Actions. Tests that need the data (never committed) are marked `needs_data` and skipped there; they still run locally. Found while setting it up: the sandbox crashed when the data folder was missing, and 12 Analyst tests were quietly running the real sandbox on real data |
| 2.5 | **Planner** agent, and connect it to the others. *Built Dec 20, 2026 as **rule-based plans (a semantic layer) + a model Planner only when the rules are unsure** (design.md ADR-12): measured first, no plan 6/10, rule-based 10/10 twice. The model fallback is built (gpt-oss-120b on Groq; qwen 7B was too weak to plan). `answer(question)` connects every agent built so far; **first end-to-end eval: 27/30** (refusals 4/4, 0 false refusals, 23 of 26 plans by rules). **Done.*** **[NEW]** Before: **early exit** for clearly unanswerable questions (profit, cost, margin → no cost data), with no LLM call. After: plan has all required fields and uses only definitions from an **approved definitions list**. Gets the Retriever's tables and unsure flags (2.4); **its tests include the 8 tricky phrasings the Retriever missed** (`evals/retriever_tricky.yaml`), which decides whether ADR-11 holds |
| 2.6 | **Reviewer** agent and the send-back loop. *Built Dec 25, 2026 (design.md ADR-13): measured first on a frozen exam of analyses (good, real wrong, planted bugs): the Analyst's checks caught 3 of 18 bad ones. Result-vs-plan rules + a gpt-oss-120b Reviewer: **23/23 caught, 17/17 routed to the right cause, 1/27 good ones wrongly rejected, 9/9 held-out cases**. Send-back loop in `answer()`, tested with a scripted model. **End to end: 28/30** (27/30 before), 3 send-backs, 0 approved but wrong; 2 of the send-backs caught code that was right only by luck. **Done.*** **[NEW]** Automatic checks run **first** (required filters present, result sanity checks), and their results are given to the LLM, which judges only what rules can't (does the code answer the question asked?). Prefer checking **results** over pattern-matching code. Verdict must be valid JSON with a specific reason **and its cause**: an analysis problem goes back to the **Analyst** (fresh context + the reason); a plan problem goes back to the **Planner**. Both count toward the same 2-send-back limit |
| 2.7 | **Storage MCP server** (a local folder for now) + the **Writer** agent. *Built Dec 26, 2026 (design.md ADR-14): report template filled by code, charts by rules, the answer sentence from a **template for 24 of 27** answers and a local model for the rest; **0 number-check failures**; storage writes only under each run's folder. **Done.*** **[NEW]** The report is a **fixed template** filled in by code (table, chart, code, assumptions, limitations). The LLM writes only the 1–2 sentence answer. After: **number check:** every number in the text must appear in the sandbox output |
| 2.8 | **The orchestrator in plain Python:** passes outputs between agents, handles the send-back loop, updates status. **Limits on every run:** maximum steps, tokens and time *Built Dec 27, 2026 (design.md ADR-15): a Budget around the model and the sandbox, 25 calls / 40K tokens / 10 min, checked before every call; status updates live; tests force each limit. Largest real run: 25K tokens, 12 calls. **Done.*** |
| 2.9 | **Local tracing:** OpenTelemetry traces viewed in **Jaeger** (running in Docker). You see every step's timing before any cloud is involved. **[NEW]** Each trace records the question tags, the prompt modules used, and every rule check (pass/fail) *Built Dec 27, 2026 (ADR-16): OpenTelemetry, a span per stage, model call and sandbox run, every rule check an event; Jaeger 2.23 in Docker; off unless switched on. The first trace found a Reviewer bug. **Done.*** |
| 2.10 | **An evaluation runner:** runs all 30 questions and scores accuracy, time and cost. **[NEW]** Also run it **with the rules turned off** and compare. That gives you real numbers for what the rules save and how much they improve accuracy *Built Dec 27, 2026 (ADR-17): accuracy, p50/p95 time, cost as charged and at the eval price. **Rules on vs off: 23/30 vs 22/30, but 0 vs 4 wrong answers approved, and 43% less cost.** Found: `RULES=off` didn't reach the Planner or the early exit. **Done.*** |
| 2.11 | **[NEW] Per-agent tests:** test one agent at a time, using **saved inputs** (the previous agents' outputs from a good run, i.e. the checkpoints) and checks on its output: Planner → right metric, filters and definitions; Retriever → the expected tables and columns; Analyst → result matches the gold answer; Reviewer → **rejects deliberately broken analyses** (e.g. cancellations left in) and accepts good ones; Writer → every number matches its input, all sections present. **Record and replay:** each full eval saves every agent's input and output per question as the **baseline**. To test a changed agent, replay the previous agent's saved output into it. **Score against the gold answers, not the old output** (different isn't better); compare with the old output only to spot regressions, by meaning (numbers, columns, verdict), not wording. A new output replaces the baseline only if it's at least as correct. **When an agent's baseline changes, rerun the tests of every agent after it**, because their saved inputs are now out of date. Replay covers only the paths that were recorded, so loops (fix-the-error, send-back) are still tested by the full eval. **Which tests run when:** one agent's prompt changed → that agent's tests (~30 calls) **plus the 5-question smoke test end to end** (catches changes that break the agents after it); several agents, rules or the model changed → the full eval *Built Dec 27, 2026 (ADR-18): each eval records every agent's input and output; baseline `evals/baseline/rules-on.json`; replay per agent scored against gold (Retriever 26/26, Planner 25/25, Writer 23/23, 0 regressions); `--smoke` (5 questions); `which_tests` from git diff. **Done.*** |

**Done when:** most test questions are answered correctly on your laptop, you can open any run's trace, and you have a with-rules vs. without-rules comparison.

**Phase 2 done (Dec 27, 2026):** 23–28 of 30 correct across runs (the local Analyst varies), 0 wrong answers approved with the rules on; any run's trace opens in Jaeger; rules on vs off: 23 vs 22 correct, 0 vs 4 wrong answers approved, 43% less cost (design.md ADR-17).
**Concepts:** agents, MCP, tool design, guardrails, prompt assembly, tracing, evaluation.
**Credentials on your laptop:** model-provider keys (OpenRouter, Groq) go in a local `.env` file that's **in `.gitignore`**, never in code. Use **short-lived credentials** for Bedrock (the console-sign-in option you saw when creating `vishwa-admin`), **not** permanent access keys.

---

## Phase 3: Cloud foundations with Terraform (weeks 7–8)
**Goal:** the base AWS resources, all created from code.

| Step | What you do |
|---|---|
| 3.0 | **[NEW] AWS Budgets:** a monthly budget with email alerts at 50% and 80%. First, so nothing can quietly use up your credits *Dec 31: `infra/bootstrap`: $5/month (the user's $10–20 total over the project), alerts at 50% and 80% actual and 100% forecast, counting usage **before** credits (otherwise a credits account always shows $0). **Done.*** |
| 3.1 | Install Terraform. Create the **bucket that holds Terraform's state**. **[NEW]** Structure it for **two environments (dev and prod)** from the same code *Dec 31: state bucket `analyst-agents-tfstate-<account>` in `infra/bootstrap` (versioned, encrypted, public access blocked, `prevent_destroy`, old versions kept 90 days); S3 native lock file (`use_lockfile`), no DynamoDB lock table; `infra/envs/dev` and `infra/envs/prod`, one state file each. Lock tested: a second run during an apply gets "Error acquiring the state lock". Laptop login: `aws login` (short-lived, no access keys): IAM Identity Center needs AWS Organizations, which would end the free-plan credits. **Done.*** |
| 3.2 | **S3:** a data bucket (upload the Parquet tables, the `sales_lines` view and the dictionary) and a reports bucket. Block Public Access on, encryption on (**[NEW]** learn the difference between S3-managed keys and **KMS** keys, and pick one in a decision record) *Dec 31: `infra/modules/storage`: data + reports buckets, Block Public Access, SSE-S3, HTTPS-only bucket policy, reports deleted after 30 days; `infra/scripts/upload_data.sh` uploads the 6 tables, the dictionary and the views to `v1/`. Public and plain-HTTP requests get 403. SSE-S3 vs KMS: ADR-19. **Done.*** |
| 3.3 | **DynamoDB:** a `runs` table (status, steps, costs, **[NEW]** question tags, prompt modules used, rule-check results), on-demand. **[NEW]** Design the keys from **access patterns** first: "get a run by ID", "list recent runs", "find the cached result for a question". Write the patterns down, then choose the partition and sort keys *Dec 31: `infra/modules/runs_table`: one table, partition key `pk` (`RUN#id`, `CACHE#hash`), sparse index `active_leases` for the sweeper, TTL for cache entries, on-demand; prod adds point-in-time recovery and deletion protection. "List recent runs" is out of scope in v1 (requirements.md), so not designed for. A second conditional create is refused. ADR-20. **Done.*** |
| 3.4 | **IAM roles,** one per component, with only the permissions it needs. Write them down before creating them. **[NEW]** Store the model provider's API key in **SSM Parameter Store** (SecureString, free) and let only the orchestrator's role read it *Dec 31: `infra/modules/iam`: submit, orchestrator, sandbox and sweeper roles, each with only its permissions (table in the module and ADR-21); the API key slot `/analyst-agents/<env>/openrouter-api-key` is created with a placeholder and the real key set with the CLI, so it never enters Terraform state. 17 of 17 allowed/denied checks pass in the IAM policy simulator. **Done.*** |
| 3.5 | Practice **`terraform destroy`** and **`apply`**, so you trust that you can rebuild everything *Dec 31: dev destroyed (19 resources, 11 s) and rebuilt (60 s); `plan` afterwards: no changes. Rebuild steps outside Terraform: the data upload and the API key (README). **Done.*** |

**Done when:** one command creates it all (in dev or prod), one command removes it all, and a budget alert is set.

**Phase 3 done (Dec 31, 2026):** `terraform apply` in `infra/envs/dev` or `infra/envs/prod` builds everything (19 resources), `terraform destroy` removes it, and the budget alerts are set; each role's permissions are tested, and the API key never enters Terraform state.
**Concepts:** infrastructure as code, IAM, S3, KMS, DynamoDB data modeling, environments, cost control.
**Study:** *DDIA* ch. 6 (partitioning: why key choice decides how load spreads, and hot partitions); the DynamoDB docs on single-table design and access patterns.

---

## Phase 4: The serverless pipeline (weeks 8–11)
**Goal:** submit a question in the cloud and get a report back, and handle the failures a distributed system has.

**[NEW] Before you start (a few hours):** the distributed systems fundamentals: partial failure, unreliable networks, "you can't tell slow from dead", retries + idempotency, consistency vs. availability. This is what makes every setting in this phase make sense.

| Step | What you do |
|---|---|
| 4.1 | **SQS queue + dead-letter queue.** **[NEW]** Set a **maximum receive count** (e.g. 3): a message that fails that many times moves to the dead-letter queue instead of looping forever (a **poison message**). Learn how to inspect the DLQ and **redrive** a message after fixing the bug *Dec 31: `infra/modules/pipeline`: queue (visibility 900 s > the orchestrator's 720 s) + dead-letter queue after 3 receives, redrive allowed from the run queue only. **Done.*** |
| 4.2 | **Submit Lambda + API Gateway:** creates the run record, sends a message to the queue, returns the run ID. **[NEW]** Runs the cheap input rules (e.g. the unanswerable-question check) so obvious cases return straight away without queueing *Dec 31: `services/api/handler.py` behind a REST API: writes the record, then sends the message, then returns the ID (a send failure marks the run failed, never "queued" forever); clearly unanswerable questions answered on the spot (9 s, no queue, no model). **Done.*** |
| 4.3 | **Orchestrator Lambda:** takes messages from the queue and runs the agents (MCP servers still local, or packaged in for now). The rules layer and prompt modules are packaged with it *Dec 31: `services/orchestrator/handler.py`: one image for both functions (arm64, 1.6 GB, `infra/scripts/deploy.sh`); keys from SSM, tables from S3 to /tmp per container; every agent on Groq's free tier (`cloud` profile); at most 2 at once. First real run found the sandbox's address-space limit aborting pyarrow on Linux (fixed: build log). q03 in the cloud: correct, 6 s, 2 model calls. **Done.*** |
| 4.4 | **Status endpoint:** `GET /runs/{id}` reads from DynamoDB *Dec 31: `GET /runs/{id}`, strongly consistent read; status, stage and live status line. **Done.*** |
| 4.5 | **Report link:** a presigned URL for the report in S3 *Dec 31: presigned link to `reports/<run_id>/report.md`, expires after an hour; without the signature: 403. **Done.*** |
| 4.6 | **Reliability settings:** the queue's visibility timeout longer than the Lambda timeout, retries with backoff **and jitter**, **idempotency** (a run is never processed twice). **[NEW]** Implement idempotency with a **DynamoDB conditional write** that "claims" the run: only the first worker succeeds. Write down the guarantee: *at-least-once delivery + idempotent processing = effectively exactly-once*. **[NEW]** The claim is a **lease** that expires, so a crashed worker's run can be taken over. Check "already done?" first, and mark a run done **before** deleting its message *Dec 31: claim = one conditional write (`services/runs.py`): only if queued, or running with an expired lease; finished runs are never claimed again; a duplicate message is skipped. Order: report → mark done (fenced) → message deleted. Model retries now use equal jitter. Unit-tested (moto DynamoDB) and passed the cloud failure tests (4.11). **Done.*** |
| 4.6b | **[NEW] Temporary vs. permanent errors:** catch errors in the worker. **Temporary** (throttling, timeouts) → let SQS redeliver. **Permanent** (bug, bad data, run limit reached) → mark the run failed with a reason and delete the message straight away, because retrying would fail the same way. Only real crashes (Lambda timeout, out of memory) rely on redelivery *Dec 31: temporary (retryable model errors after the model layer's own retries, AWS throttling) → run released to queued, message delayed 30–60 s × 2^attempt with jitter, retried; 3rd attempt fails it. Permanent → failed with the reason, message deleted. Unreadable message → poison: back in 10 s, dead-letter queue after 3 receives. Unit-tested (moto DynamoDB) and passed the cloud failure tests (4.11). **Done.*** |
| 4.6c | **[NEW] Checkpoints:** save each stage's output (plan, retrieval, analysis) with the run, or in S3 if large. A retried run **resumes from the last finished stage** instead of repeating paid model calls. Measure what a retry costs with and without checkpoints *Dec 31: checkpoints after the plan and after the Reviewer's approval, stored on the run; a retry resumes (after approval: only the Writer runs, 0 Analyst or sandbox calls). Unit-tested (moto DynamoDB) and passed the cloud failure tests (4.11). **Done.*** |
| 4.6d | **[NEW] Heartbeats and a sweeper:** Lambda requires the queue's visibility timeout to be **at least the function timeout** (~12 min here), so SQS alone would take ~12 min to notice a crash. Instead, keep the **lease in DynamoDB**: the working worker renews it every ~60 s (lease length 2 min). A small **sweeper** Lambda, run every minute by an EventBridge schedule, finds runs whose lease has expired and **sends a new message** for them; the claim and fencing token stop the old message from causing a duplicate. Count attempts in the **run record** (max 3 → failed + alarm), because a new message resets SQS's receive count. Result: a crashed run is picked up within ~2–3 minutes, and a slow-but-alive worker is never duplicated *Dec 31: 2-min lease, heartbeat thread every 60 s, sweeper Lambda every minute (EventBridge) on the sparse index `active_leases`; 5-min grace after a requeue; `attempt` is the fencing token on every worker write; attempts counted in the record (max 3). Unit-tested (moto DynamoDB) and passed the cloud failure tests (4.11). **Done.*** |
| 4.7 | **[NEW] Run state machine:** queued → planning → … → done / failed / can't answer. Only valid transitions are allowed, enforced with conditional writes. **Optimistic locking** (a version number on the record) so two writers can't overwrite each other's updates *Dec 31: transitions queued → running → done | cant_answer | failed, running → queued (release, requeue), enforced by conditions; `version` bumped on every write, the sweeper's writes require the version it read (optimistic locking). Unit-tested (moto DynamoDB) and passed the cloud failure tests (4.11). **Done.*** |
| 4.8 | **[NEW] Consistency choice:** status reads are eventually consistent by default. Decide where a **strongly consistent read** is worth paying for, and write it down *Dec 31: status reads strongly consistent (a user right after submitting must see the run); cache reads eventually consistent (a miss costs only a recompute); worker writes conditional. ADR-23. **Done.*** |
| 4.9 | **[NEW] Caching:** the same question (normalized) on the same data version returns the stored result, with an expiry. Key = hash of question + data version + **release version** (code, prompts, model), so a new release never serves an old, possibly wrong answer. Measure the cache hit rate *Dec 31: key = sha256(normalized question | data version | release = the image tag, which covers code, prompts and model config); 7-day TTL. In the cloud: the repeat of q13 answered from the cache in 0.12 s vs 15 s. Hit rate: a metric in Phase 6. **Done.*** |
| 4.10 | **[NEW] Protect the API:** an **API key** (or IAM-signed requests) and a **usage plan** with rate limits (requests per second and per day) *Dec 31: API key required on both routes; usage plan 2 requests/s (burst 5), 200/day. **Done.*** |
| 4.10b | **[NEW] Design for two versions at once:** put a `schema_version` in every queue message and run record. Readers **ignore fields they don't know** and handle **missing fields** (tolerant readers). Tag every run with its **release version**: code version, prompt version and model ID. This prepares for Phase 7, when old and new versions run side by side *Dec 31: `schema_version` in every message and record; the orchestrator reads messages tolerantly (unknown fields ignored, missing version = 1); every run records its release (image tag) and the provider/model per agent. **Done.*** |
| 4.11 | **[NEW] Break it on purpose:** (a) send the same message twice → processed once; (b) kill the orchestrator mid-run → the run is retried or ends in the dead-letter queue, never stuck; (c) try to give the queue a visibility timeout *shorter* than the Lambda timeout → AWS refuses to create the trigger; work out what double processing that rule prevents, and why it makes the sweeper in 4.6d necessary; (d) make Bedrock throttle → backoff and jitter recover; **[NEW]** (e) a **poison message** that crashes every worker at the same point → stops after the maximum receive count, lands in the DLQ, run marked failed, alarm sent; (f) crash after the Analyst stage → the retry **resumes from the checkpoint** and repeats no earlier model calls; (g) crash with heartbeats on → the run is picked up again within ~2 minutes. Write each one up as a debugging story *Dec 31: `infra/scripts/break_it.py dev`, all pass. (a) one claim, one skip. (b) 3 crashes → failed, "stopped responding on attempt 3 of 3", never stuck; found a bug, the crash hook was lost on requeue, so hooks now live on the run record. (c) refused: "Queue visibility timeout: 60 seconds is less than Function timeout: 720 seconds". (d) Groq throttling instead of Bedrock: 4 runs at once, 16 retries, all done. (e) poison → dead-letter queue in 31 s. (f) resumed from "approved": 1 model call and 446 tokens instead of 4 calls and 6,473. (g) covered by b and f: picked up within ~3 min. Build log entry 8. **Done.*** |

**Done when:** `curl` submits a question and gets back a report link a few minutes later, and all four failure tests behave correctly.
**Concepts:** serverless, asynchronous processing, queues, idempotency, leases, timeouts, heartbeats, poison messages and dead-letter queues, temporary vs. permanent errors, checkpointing, state machines, optimistic concurrency, consistency models, caching, rate limiting, authentication, failure testing.
**Study:** *DDIA* ch. 8 (unreliable networks, timeouts, faults), ch. 5 (replication and replication lag), first half of ch. 9 (consistency guarantees); the SQS docs on visibility timeout and at-least-once delivery.

---

## Phase 5: MCP servers in the cloud, plus networking (weeks 11–13)
**Goal:** each tool running as its own service, with the sandbox properly isolated.

| Step | What you do |
|---|---|
| 5.1 | Deploy the **catalog-search** and **storage** MCP servers as Lambdas (stateless Streamable HTTP), accepting **only IAM-signed requests** *Dec 31: `services/mcp_http` (MCP Streamable HTTP, stateless, JSON replies, via Mangum) + `infra/modules/mcp_servers`: function URLs with AWS_IAM auth; catalog role = logs only, storage role = `reports/*` only; storage moved to S3. `infra/scripts/mcp_checks.py dev`: unsigned → 403, signed → works. ADR-25. **Done.*** |
| 5.2 | **The sandbox's network isolation,** where Concept 4 gets used: put the sandbox Lambda in a **private subnet with no NAT gateway**, so it has **no internet access**. Give it an **S3 gateway endpoint** (free) so it can still read the data. **[NEW]** Package the sandbox as a **Lambda container image** (pandas and friends exceed the zip size limit): learn the image size limits, ECR, and how image size affects **cold starts** *Dec 31: `services/sandbox/handler.py` + `infra/modules/{network,sandbox}`. The same arm64 image as the pipeline (376 MB compressed in ECR, limit 10 GB). 2 private subnets, no internet gateway or NAT; an S3 gateway endpoint whose policy allows reading only the data bucket; a security group allowing HTTPS only to S3's prefix list. The orchestrator calls it with an IAM-signed Invoke (`SANDBOX_FUNCTION`). Its role lost write access to reports: read data + logs + network interfaces only. A real question (q13) is answered correctly through it: 19,627. ADR-24. **Done.*** |
| 5.3 | Point the agents at the cloud MCP servers. **[NEW]** Make sure the **trace context** travels with every MCP request, so sandbox spans appear inside the run's trace *Dec 31: the Retriever searches through the cloud catalog (`CATALOG_URL`), reports are saved through the storage server (`STORAGE_URL`), code runs in the sandbox function. Each call carries `traceparent`; the run record saves the trace ID. A real question (UK revenue 2011, £7,590,460.61, matches gold): its trace ID found in the sandbox's log (1), the catalog's (3 searches) and storage's (1 save). The spans themselves go to X-Ray in Phase 6. **Done.*** |
| 5.4 | **Test the isolation:** have the sandbox try to reach a website. It **must fail** *Dec 31: `infra/scripts/sandbox_checks.py dev`. A website by name or by IP address: blocked. The code's own process has no credentials. **But the parent's credentials are readable through `/proc`**, so the worst case was tested too: with stolen credentials, code can read the public data and nothing else (writes to reports or data: AccessDenied; SSM keys and STS: no route, timeout). **Done.*** |
| 5.5 | **[NEW] Measure cold starts:** time the sandbox's first run vs. warm runs. This feeds the breakdown in Phase 6 and the bottleneck work in Phase 8 *Dec 31: cold call 3.2 s round trip (Lambda init 199 ms + loading the tables from S3 1.5 s + code 1.1 s); warm 0.92 s (mostly starting the code's Python process: ~0.8 s). Not measured: the same function outside the network, for comparison. **Done.*** |

**Done when:** the agents use all three cloud tools, the sandbox provably can't reach the internet, and you know its cold-start cost.
**Concepts:** VPCs, private subnets, endpoints, least privilege, MCP transport and authentication, container images, cold starts, context propagation.
**Study:** AWS VPC basics (subnets, route tables, NAT vs. endpoints); Lambda execution environments and cold starts.

---

## Phase 6: Monitoring, AgentWatch-style (weeks 13–15)
**Goal:** for any run, show **where its time and cost went**, and get alerts when something goes wrong.

| Step | What you do |
|---|---|
| 6.1 | Send OpenTelemetry traces from every Lambda to **X-Ray/CloudWatch** *Dec 31: OTLP to X-Ray, SigV4-signed, stored in `/analyst-agents/<env>/spans`, from the orchestrator, catalog, storage and evaluator (the closed-network sandbox logs the trace ID). One run = 18 spans, including the servers' own. ADR-26. **Done.*** |
| 6.2 | **Structured logs** with the run ID and step ID on every line *Dec 31: every orchestrator, sandbox and MCP-server line is JSON with `run_id`; the `finished` line adds `trace_id`, `model_retries` and the breakdown. **Done.*** |
| 6.3 | **The working-vs-waiting breakdown:** after each run, calculate the shares (queue, model inference, sandbox startup, sandbox work, retrieval, **[NEW]** rule checks) and save them with the run *Dec 31: from the run's own spans (a collector span processor), saved on the record and the `finished` line. First real run: sandbox work 53% (a cold container's first `import pandas`, ~19 s), queue 10.5%, retrieval 9.6%, model 5%. **Done.*** |
| 6.4 | **A few key metrics:** success rate, p95 time, cost per run, throttles, **[NEW]** early exits and rule-check failures by check. Kept to a small number to stay within the free allowance *Dec 31: 10 metrics from log lines (exactly the free 10): runs done/can't answer/failed, early exits, requeues, poison messages, sandbox cold starts, model retries, tokens, nightly accuracy. **Done.*** |
| 6.5 | **A dashboard + alarms** (failed runs, anything in the dead-letter queue, rising cost) → an email *Dec 31: 6 alarms by email (SNS, confirmed) + one dashboard; cost = tokens per hour. A test alarm was sent and delivered to the topic. **Done.*** |
| 6.6 | **A nightly evaluation** with EventBridge Scheduler, tracking accuracy over time *Dec 31: the evaluator function at 07:00 UTC asks the 5 smoke questions through the cloud path; first run 5/5 (after fixing the gold-answer bug); accuracy is the `EvalAccuracy` metric, alarm below 0.8. **Done.*** |

**Done when:** one trace shows a run's full breakdown, and you've received a test alarm by email.
**Concepts:** observability, service level objectives, alerting, measuring quality.
**Study:** "metrics tell you something is wrong, traces tell you where, logs tell you why"; SLOs and error budgets (the Google SRE book, the SLO chapter); *DDIA* ch. 8, the section on clocks (why timestamps across machines can't be fully trusted).

---

## Phase 7: CI/CD (weeks 15–16)
**Goal:** every change is tested and deployed automatically.

| Step | What you do |
|---|---|
| 7.1 | GitHub Actions: tests and linting on every pull request, **[NEW]** including the rules and prompt-builder unit tests. *Tests on every pull request were moved forward to Phase 2 (Dec 19, 2026, `.github/workflows/tests.yml`); 7.1 adds linting and the parts that need AWS* *Dec 31: ruff (bug-catching rules F, E4/E7/E9, B) + Terraform fmt/validate join the tests on every PR; 18 findings fixed or justified. **Done.*** |
| 7.2 | An **OIDC role**, so GitHub can deploy without stored AWS keys *Dec 31: `infra/ci`: GitHub OIDC provider, plan role (PRs only, read-only, no model keys) and deploy role (GitHub environments dev/prod, main only; no IAM beyond our roles). This repo uses GitHub's immutable subject claim (`repo:Owner@id/repo@id`). **Done.*** |
| 7.3 | `terraform plan` shown on pull requests, `apply` on merge *Dec 31: `plan.yml` comments the plan on PRs (PR #18: "No changes"); `deploy.yml` on merge to main. Jan 1, 2027: three merges (PRs #18, #19, #20) each started a deploy with nobody at the keyboard. The first two exposed two bugs in the prod step (a "dirty" image tag, an image index Lambda rejects); the third passed end to end. **Done.*** |
| 7.4 | **The accuracy check:** a deploy is blocked if test-set accuracy drops. **[NEW]** It runs on any change to prompts, prompt modules or rules too, not just code. **Tiered (NFR-22):** one agent changed → that agent's tests + the 5-question smoke test; several agents, rules or the model changed → the full eval; the full eval also runs weekly, only if something changed *Dec 31: `gate.py`: the deployed evaluator's smoke score must be ≥ 0.8; keys stay in AWS. Proven: it blocks (exit 1). Jan 1, 2027: three deliberately bad changes, on OpenRouter: rounding to the thousand (4/5), a prompt line dropping returns (5/5: the rules layer overrode it), net revenue defined without returns (4/5). **All three passed at ≥ 0.8**, so the minimum is now **1.0**: good code scored 5/5 in every run, and a unit test shows a 4/5 result is blocked. A live rerun of a bad change at 1.0 wasn't done. Not tiered (ADR-27). **Done (threshold raised after the test found the gap).*** |
| 7.5 | **[NEW] Dev → prod promotion:** merges deploy to dev first; prod gets the same build only after dev passes *Dec 31: `promote.sh`: prod gets dev's image, copied between registries, after dev's canary and gate pass. Jan 1, 2027: prod was built by the third merge deploy (46 resources), with **the same image digest** as dev (`promote.sh` now copies with skopeo and refuses a different digest). A real question through prod's API: done in 21.5 s, UK 2011 net revenue £7,590,460.61 (correct). **Done.*** |
| 7.6 | **[NEW] Gradual rollout with Lambda aliases:** send a small share of traffic to the new version, watch errors, then shift fully, or **roll back automatically** if errors rise *Dec 31: orchestrator versions + `live` alias; `canary.py`: pre-traffic check, 10%, alarm watch, promote or roll back. CodeDeploy isn't in the free plan. Proven: a deliberately broken version failed the pre-traffic check and never got traffic (exit 1). **Done.*** |

| 7.7 | **[NEW] A data change across releases (expand → migrate → contract):** rename a field in the run record over **three releases**, with a canary each time. (1) Expand: write both the old and new field. (2) Migrate: read the new one. (3) Contract: stop writing the old one. First, **try it the wrong way in dev** (rename in one release, run a canary) and watch the old version break on new records. Then do it properly. Write it up as a debugging story *Dec 31: `sentence` → `answer` in R1 expand (v3) → R2 migrate (v4, 51 records backfilled) → R3 contract (v5), each through the canary; then a mid-run rollback R3 → R2: all runs done. The wrong way (one release) is a test: answers lost in both directions. **Done.*** |
| 7.8 | **[NEW] Release in the middle of a run:** start several runs, release a new version while they're in progress, and check every run finishes correctly. Then roll back mid-run and check again *Dec 31: `midrun_release.py`: release v1 → v2 with 4 runs in flight (2 served by each), then roll back v2 → v1 mid-run: all runs done, attempt 1. **Done.*** |

**Done when:** a merge deploys by itself, a deliberately bad prompt change gets blocked, a deliberately broken version is rolled back automatically, and a field rename survives a canary and a rollback.
**Concepts:** CI/CD, OIDC, safe deployments, environments, canary releases, rollback, backward compatibility, expand → contract changes, versioned messages.
**Study:** *DDIA* ch. 4 (encoding and evolution: backward and forward compatibility, schema changes while old and new code run together); blue/green vs. canary vs. rolling releases.

---

## Phase 8: Scale and harden (weeks 16–17)
**Goal:** find the limits and fix them, with numbers.

| Step | What you do |
|---|---|
| 8.1 | **Load test:** 50 questions submitted at once |
| 8.2 | Use **your own breakdown** to find the first bottleneck (likely model throttling or sandbox startups) |
| 8.3 | Fix it, for example with backoff and jitter, concurrency limits, or caching the search index, and **measure again**. **[NEW]** Use **reserved concurrency** on the orchestrator as a throttle that protects Bedrock: the queue absorbs the excess (backpressure) |
| 8.4 | A security review: roles, sandbox, secrets, public access *Jan 1, 2027: `docs/security-review.md`, checked against the live account and repo. 11 findings: 5 fixed (`main` protected by a ruleset, account-wide S3 public-access block, a leftover GitHub secret deleted, prod approvals and secret scanning once the repo went public), 5 accepted with reasons, 1 not a problem. **Done.*** |
| 8.5 | A cost report: cost per question, and what drives it. **[NEW]** Include what the rules saved (from the with/without comparison) and what the cache saved |
| 8.6 | Write up the **scaling design** for 10× and 100× (on paper). **[NEW]** Include: DynamoDB key design under load (hot partitions), Bedrock quotas, sandbox concurrency, what you'd move from Lambda to containers and why |

**Done when:** you have **before-and-after numbers** for p95 time, success rate and cost.
**Concepts:** reliability, backpressure, cost optimization, designing for growth.
**Study:** *DDIA* ch. 11 (the messaging parts); queueing basics (why latency explodes as utilization nears 100%).

---

## Phase 9: Write-up and interview prep (week 18)
| Step | What you do |
|---|---|
| 9.1 | A README with the architecture diagram, the decision records and the results, **[NEW]** including the with-rules vs. without-rules numbers |
| 9.2 | A short demo video |
| 9.3 | A 2-minute walkthrough of the system, plus the debugging stories you collected |
| 9.4 | **Shut down** or reduce everything before your credits end |

---

## Repository layout

```
analyst-agents/
├── docs/            design.md, decisions/ (the decision records)
├── data/            scripts to download, convert and check the data (not the data itself), the sales_lines view
├── evals/           the 30 tagged questions, correct answers, the evaluation runner
├── agents/          planner, retriever, analyst, reviewer, writer
├── rules/           [NEW] question classifier, before/after checks, number check
├── prompts/         [NEW] base prompts per agent, prompt modules, prompt builder
├── orchestrator/    [NEW] the plain-Python flow control and run limits
├── mcp_servers/     catalog/, sandbox/, storage/
├── services/        submit, orchestrator, status (the Lambda code)
├── observability/   tracing setup, breakdown calculation, dashboards
├── infra/           Terraform
└── .github/         CI/CD workflows
```

---

## Concepts map

Use this as a study and interview checklist. **"Learned in"** is where you meet the concept in practice.

### System design
| Concept | Learned in |
|---|---|
| Requirements, estimates, trade-offs, decision records | 0.1–0.7 |
| Data modeling | 1.3–1.4, 3.3 |
| Asynchronous processing, queues, decoupling | 4.1–4.3 |
| Polling vs. push for status | 4.4 |
| Caching | 4.9 |
| Rate limiting, authentication | 4.10 |
| Least privilege, isolation | 3.4, 5.1–5.4 |
| Observability: traces, metrics, logs, SLOs | 2.9, Phase 6 |
| Evaluation of AI systems, quality gates | 1.7, 2.10, 6.6, 7.4 |
| Guardrails around LLMs | 2.3–2.7 |
| Safe deployment: environments, canaries, rollback | 3.1, 7.5–7.6 |
| Designing for two versions at once: backward compatibility, versioned messages, expand → contract | 4.10b, 7.7–7.8 |
| Backpressure, bottlenecks, scaling to 10× / 100× | Phase 8 |
| Cost as a design constraint | 0.2, 3.0, 8.5 |

### Distributed systems
| Concept | Learned in |
|---|---|
| Partial failure | 4.11 |
| Unreliable networks; slow vs. dead | 4.6, 4.11 |
| At-least-once delivery, idempotency, effectively exactly-once | 4.6 |
| Timeouts and how they interact | 4.6, 4.11 |
| Retries, backoff, jitter | 4.6, 8.3 |
| Temporary vs. permanent errors (when retrying helps) | 4.6b, 4.11 |
| Checkpointing and resuming work | 4.6c, 4.11 |
| Leases and heartbeats (detecting crashed workers) | 4.6, 4.6d, 4.11 |
| State machines across services | 4.7 |
| Optimistic concurrency control | 4.7 |
| Consistency models (eventual vs. strong) | 4.8 |
| Failure isolation: poison messages, dead-letter queues, redrive | 4.1, 4.11, 6.5 |
| Context propagation | 2.9, 5.3 |
| Partitioning, hot partitions | 3.3, 8.6 |
| Backpressure | 8.3 |
| *Not covered here (later deep dive):* consensus (Raft), replication you manage, distributed transactions, logical clocks | — |

### AWS
| Service / topic | Learned in |
|---|---|
| IAM, roles, least privilege, OIDC | 3.4, 7.2 |
| S3, Block Public Access, encryption, KMS, presigned URLs | 3.2, 4.5 |
| DynamoDB: keys, conditional writes, consistency, on-demand | 3.3, 4.6–4.8 |
| Lambda: timeouts, concurrency, container images, cold starts, aliases | 4.2–4.3, 5.2, 5.5, 7.6, 8.3 |
| API Gateway: API keys, usage plans | 4.2, 4.10 |
| SQS: visibility timeout, dead-letter queues | 4.1, 4.6 |
| VPC: private subnets, route tables, gateway endpoints, no NAT | 5.2 |
| ECR | 5.2 |
| Model providers (Ollama, Groq, OpenRouter, Bedrock): config-based model layer, quotas, throttling | 2.0, 8.2 |
| CloudWatch, X-Ray, alarms, dashboards | Phase 6 |
| EventBridge Scheduler | 6.6 |
| AWS Budgets | 3.0 |
| Terraform: state, environments, destroy/apply | Phase 3 |

---

**First step: 0.1, requirements.** Write down a few **functional** ones (what it does) and a few **non-functional** ones (how well), in your own words. The detailed project explanation has most of them in it. **[NEW]** Include at least one requirement about cost and one about hallucination, since those are what the rules layer is for. Send them over and we'll refine them together.
