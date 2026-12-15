# Requirements: Analyst Agents (v1)

**Purpose:** answer plain-English questions about the Online Retail II sales data with answers that are **correct, checkable and explained**: faster than waiting for an analyst, more trustworthy than asking a chatbot.

**User:** one user (the owner), acting as a business person asking questions about the store's sales. No sign-in in v1.

**How to read this file:**
- **FR** = functional (what it does). **NFR** = non-functional (how well).
- Each requirement has a **Why** (the reason it exists) and a **Verified by** (how we'll know it's met).
- Requirements say **what**, not **how**. The design (queues, Lambdas, MCP…) lives in `design.md` and must trace back to these IDs.
- Numbers marked **(to confirm)** are starting estimates. Step 0.2 and the first eval runs will confirm or change them. Changing one needs a note saying why.

---

## Functional requirements

| ID | Requirement | Why | Verified by |
|---|---|---|---|
| **FR-1** | The user submits one question in plain English and **immediately** (within ~2 s) receives a run ID with status "queued". | A run takes minutes; the user shouldn't wait on an open connection. | API test: response time and body |
| **FR-2** | The user can check a run's status by its ID, and see which stage it's in: queued, planning, finding data, analyzing, reviewing, writing report, then done, failed or can't answer. | The user needs to know the run is progressing, not stuck. | API test through a full run |
| **FR-3** | When a run is done, the user gets a link to a report containing: the answer in 1–2 sentences, a supporting table, a chart, the definitions and assumptions used, the code that produced the numbers, and the limitations. | Each part lets a person verify the answer instead of trusting it. | Report structure check on every eval run |
| **FR-4** | If a question can't be answered from the data, the system says so and gives the reason, instead of answering. | Guessing produces confident wrong answers. | Unanswerable questions in the eval set |
| **FR-5** | If a run fails (error or limit reached), its status is "failed" with a reason. No partial or unverified answer is ever shown. | The user must be able to tell "impossible question" from "system broke". | Failure tests (Phase 4) |
| **FR-6** | When a term has more than one reasonable definition (e.g. "order value"), the system applies the approved definition and states it in the report. | Two correct analyses can disagree only by definition; the choice must be consistent and visible. | Eval questions with ambiguous terms |
| **FR-7** | Asking the same question again on the same data returns the stored result without redoing the analysis. | Saves time and model cost; the answer can't have changed. | Repeat-question test; cache hit rate |

---

## Non-functional requirements

### Correctness and trust

| ID | Requirement | Why | Verified by |
|---|---|---|---|
| **NFR-1** | Every number in a report comes from code executed on the data. None come from the model's own text or knowledge. | LLMs make up numbers. | Automatic number check on every run |
| **NFR-2** | Every answer follows the data rules: revenue is net (gross sales − returns) and the breakdown is shown (ADR-10); returns are product lines on cancellation invoices, not negative quantities on normal invoices (those are stock write-offs); rows with no customer ID excluded from customer-level answers and the count reported; non-product codes (postage, fees, adjustments) excluded from product answers. | These rules decide whether an answer is right or wrong. | Trap questions in the eval set; Reviewer checks |
| **NFR-3** | Accuracy on the 30-question eval set is **at least 85%** **(to confirm)**, and **every** unanswerable question is refused with the right reason. | Without a target, "good enough" is a feeling. | Eval runner score |
| **NFR-4** | Tables and columns used are checked against the data dictionary, and numbers in the text against the executed output, automatically on every run. | Hallucination must be caught by checks, not hoped away. | Rule-check results recorded per run |
| **NFR-5** | Every assumption the analysis makes is listed in the report. | Hidden assumptions make an answer impossible to verify. | Report structure check |

### Performance and scale

| ID | Requirement | Why | Verified by |
|---|---|---|---|
| **NFR-6** | Under normal load, 95% of runs finish within **5 minutes** of **starting** (time waiting in the queue not counted) **(to confirm)**; typical runs take 2–3 minutes. | Users will wait minutes, not much longer. Under a burst (NFR-7) runs may wait in the queue; that's allowed. | p95 from traces |
| **NFR-7** | **50 questions** submitted at once all complete, with none lost. They may take longer than usual. | The system must degrade gracefully under load, not drop work. | Load test (Phase 8) |

### Reliability

| ID | Requirement | Why | Verified by |
|---|---|---|---|
| **NFR-8** | No accepted run is ever lost. | A user with a run ID must always get an outcome. | Failure test: kill the worker mid-run |
| **NFR-9** | No run is processed twice, even if it is delivered twice. | Double processing wastes money and can write conflicting results. | Failure test: duplicate delivery |
| **NFR-10** | Temporary failures (throttling, timeouts) are retried automatically; permanent failures are not retried. A run is attempted **at most 3 times** **(to confirm)**; runs that keep failing end as "failed", are kept for inspection, and trigger an alert. A retried run does not repeat stages that already finished, and a crashed run is picked up again within **~2 minutes** **(to confirm)**. | Temporary errors shouldn't fail runs; permanent ones shouldn't loop forever, waste money on repeated work, or disappear. | Failure tests: throttling, poison message, crash and resume |

### Safety and security

| ID | Requirement | Why | Verified by |
|---|---|---|---|
| **NFR-11** | AI-generated code can't reach the internet, can't change or delete the data, and can only write to the reports area. | Generated code is untrusted code. | Isolation test: a request to a website must fail |
| **NFR-12** | Every run is bounded: at most **3** fix-the-error retries per attempt, **2** Reviewer send-backs, **~25** model calls, a token cap, **30 s / 1 GB** per code execution, and **10 minutes** in total **(all to confirm)**. | Any loop involving an AI needs a hard end, or one bad run can cost real money. | Tests that force each limit |
| **NFR-13** | Only the owner can call the API, and requests are rate-limited. | A public, unlimited endpoint that calls paid models is a cost risk. | Calls without a key are rejected; burst test |
| **NFR-14** | Every component has only the permissions it needs. No long-lived credentials on the laptop or in CI. Reports are private, and report links expire. | Limits the damage from any bug or leak. | Security review (Phase 8) |

### Cost

| ID | Requirement | Why | Verified by |
|---|---|---|---|
| **NFR-15** | Cost per question, averaged over normal and bad runs, is **under $0.01** with the chosen models **(to confirm)**. | LLM calls are the main variable cost (>95%), and the budget is $0 out of pocket (NFR-16). | Cost recorded per run |
| **NFR-16** | **$0 out of pocket.** Model calls are paid only from free tiers, the **$3 OpenRouter credit** and the **AWS credits**; AWS is **~$0 when idle**. Every paid key has a **spending limit** (OpenRouter key limit, AWS budget alert) so a bug can't spend past it. The eval stays within its own share of the credit. | It's a learning project with no budget; one user means the system is idle most of the time. | OpenRouter usage page; AWS billing; budget alert test |
| **NFR-17** | What the rules layer saves (cost and accuracy) is measured, not assumed. | Any feature added "to improve X" needs a before-and-after number. | Eval with rules on vs. off |

### Observability

| ID | Requirement | Why | Verified by |
|---|---|---|---|
| **NFR-18** | For any run, you can see every step with its timing, each model call with tokens and cost, each code execution, Reviewer rejections and rule-check results. | Without this, a slow, costly or wrong run can't be explained or fixed. | Open any run's trace |
| **NFR-19** | Overall success rate, p95 time, cost per run and accuracy over time are tracked, with email alerts for failed runs, stuck runs and rising cost. | Problems should be noticed by an alert, not by accident. | Dashboard; test alarm received |

### Maintainability and quality over time

| ID | Requirement | Why | Verified by |
|---|---|---|---|
| **NFR-20** | All infrastructure can be created and destroyed from code with one command. | A system that can only be rebuilt from memory isn't maintainable. | Destroy and re-apply |
| **NFR-21** | Changes are tested in a non-production environment before reaching production, and a bad release can be rolled back. | Mistakes should be caught before they affect real use. | Deliberately broken release is rolled back |
| **NFR-22** | No change to code, prompts, prompt modules, rules or models is deployed if eval accuracy drops. Tests are tiered: one agent changed → that agent's tests + the 5-question smoke test; several agents, rules or the model changed → the full eval. The full eval also runs weekly, only if something changed. | AI behavior can regress silently; prompts and rules are code too. | CI blocks a deliberately bad prompt change |
| **NFR-23** | The model used by each agent is set in **config**, not code. Changing provider or model (Ollama, Groq, OpenRouter, Bedrock) needs no code change, and every run records which provider and model it used. | Free tiers and credits change; the cheapest working model has to be found by the eval, per agent. | Switch an agent's model in config and the eval runs unchanged |

---

## Out of scope for v1

- Users uploading their own data, or any dataset other than Online Retail II
- Follow-up questions or conversation
- Interactive dashboards or a web UI (the API is enough)
- Multiple users and sign-in
- Cancelling a run, or listing past runs
- Alerts to anyone other than the owner
- Answers that need data the dataset doesn't contain (cost, profit, demographics, marketing)

## Constraints

- **Cloud:** AWS, on free credits that end around **late April 2027**. Models through any provider, chosen per agent in config (NFR-23): Ollama on the laptop and free tiers (e.g. Groq) for development, OpenRouter (`gpt-oss-120b`, $3 credit) for evals, Bedrock on AWS credits in the cloud phases.
- **Budget:** $0 out of pocket (NFR-16).
- **Data:** one dataset, Online Retail II (Dec 2009 – Dec 2011, ~1M rows).
- **People and time:** one person, 5–10 hours a week; finish around **mid-April 2027**.

## Numbers to confirm

| Number | Requirement | Confirmed by |
|---|---|---|
| 85% accuracy | NFR-3 | First full eval run (2.10) |
| 5 min p95 | NFR-6 | Estimates (0.2), then traces |
| Run limits | NFR-12 | Estimates (0.2), then real runs |
| $0.01 per question, $3 credit lasting through Phase 2 | NFR-15, NFR-16 | Estimates (0.2), then the cost report (8.5) |
