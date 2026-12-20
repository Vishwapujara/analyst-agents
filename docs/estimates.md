# Estimates (step 0.2)

**Goal:** check that the design can meet the requirements, using rough numbers. Round freely; being within 2–3× is fine. What matters is spotting anything **10× off**.

**Only numbers that can change a design decision are here.** Each section says which decision it feeds. If a number can't change any decision, it's left out or noted as low impact.

**Rules:**
- Write each **assumption** next to its number, so you can check it later.
- Look up real prices, model speeds and quotas (Bedrock pricing page, model docs). Don't guess them; write down the source and the date.
- Later phases **measure** the real values. Fill the "Measured" column then and compare. That's how you get calibrated.

---

## 1. Memory in the sandbox

**Decision it feeds:** is 1 GB enough for the sandbox, or do we need more memory (higher cost), loading only needed columns, or cheaper text storage?

| Item | Estimate | Assumption / how I got it | Measured (Phase 1) |
|---|---|---|---|
| Rows | 1,067,371 (~1.07 M) | UCI dataset page ("Instances"), checked Dec 14, 2026 | 1,067,371 in the file (525,461 + 541,910 in two sheets), but only **1,044,848 unique**: the sheets overlap on 1–9 Dec 2010, so **22,523 rows** appear twice. Of the unique rows, **11,812** are exact duplicates of an earlier line (removed). Clean rows: **1,033,036**; `sales_lines`: **1,003,357** rows |
| `sales_lines` in pandas memory | ~280 MB | rows × bytes per value: 4 number columns × 8 bytes ≈ 32 MB; text 55 + 55 + 60 + 80 ≈ 250 MB | **~254 MB** classic text objects; ~212 MB pandas 3 default; **~49 MB** with repeated text as `category` (all rows). ~1.04 M rows after removing cancellations, returns and non-product codes |
| Extra room the analysis needs | ~280 MB | joins and group-bys can temporarily create a copy as big as the data | (measure peak memory in Phase 2) |
| Room left in a 1 GB sandbox | ~440 MB | 1,000 − 280 − 280 | ~490 MB with classic text; ~900 MB with `category` |

**Per column, measured (all 1.07 M rows, MB):**

| Column | Type | Estimate | Classic text objects | Pandas 3 default | As `category` |
|---|---|---|---|---|---|
| Quantity | number | 8 | 8.5 | 8.5 | 8.5 |
| Price | number | 8 | 8.5 | 8.5 | 8.5 |
| InvoiceDate | date | 8 | 8.5 | 8.5 | 8.5 |
| Customer ID | number | 8 | 8.5 | 8.5 | 8.5 |
| Invoice | text | 55 | 38.8 | 38.8 | 8.5 |
| StockCode | text | 55 | 41.0 | 41.0 | 2.5 |
| Country | text | 60 | 66.6 | 22.9 | 1.1 |
| Description | text | 80 | 80.6 | 80.6 | 2.7 |
| **Total** | | **~282** | **261** | **217** | **49** |

Distinct values: Country 43, StockCode 5,305, Description 5,698, Customer ID 5,942, Invoice 53,628. Rows with no Customer ID: 243,007.

**Check:** the data fits in 1 GB with room for the analysis (~490 MB left). Storing the 4 repeated text columns as `category` cuts memory **~5×** (261 → 49 MB), leaving ~900 MB. **Decision:** keep the sandbox at 1 GB, and write the Parquet tables so text columns load as `category`. Don't shrink the memory to save money: Lambda gives more CPU to functions with more memory, so a smaller sandbox would also run slower.

**Lessons from measuring:**
- The method (rows × bytes per value) landed within ~10% of the measured total.
- **The row count from the source page was not the real count.** The two Excel sheets overlap on 1–9 Dec 2010: 22,523 rows (1,088 invoices) appear in both, identical. Counting them twice would inflate Dec 2010 revenue. Real unique rows: **1,044,848** (2.1% fewer). Lesson: check a published count against the data before trusting it.
- **11,812 exact duplicate lines** (same invoice, product, quantity, price and minute as an earlier line); 11,731 of them would have been in `sales_lines` (£57,093, 0.29% of revenue, on 4,333 invoices). **Removed** at build time (Phase 1 decision, Dec 15, 2026): most likely the same entry recorded twice, and inflated revenue is worse than slightly low revenue. Effect on the gold answers: revenue figures down 0.16–0.45%; no ranking or count changed.
- `Invoice` and `StockCode` mix numbers and text (Excel stored `489434` as a number and `C489449` as text). Parquet needs one type per column, so Phase 1 must convert them to text.
- Pandas 3 stores some text more compactly by default (Country: 67 → 23 MB), but not columns with mixed types.

*Low impact, measured instead of estimated:* raw file 43.5 MB (`online_retail_II.xlsx`, two sheets); as CSV 94.9 MB (~2.2× the xlsx); as one Parquet file **7.2 MB** (estimated ~15 MB). Row order matters for compression: the original order (lines grouped by invoice) gives 7.2 MB, sorted by date 11.8 MB, shuffled randomly 18.7 MB. None of these change a decision.

---

## Prices and speeds used below

| Item | Value | Source / status |
|---|---|---|
| Claude Sonnet 5.5 | $2 input / $10 output per 1 M tokens; cached input $0.10 | Anthropic price list (Nov 2026). **Bedrock prices can differ: check the Bedrock pricing page and replace.** |
| Claude Haiku 5.5 | $0.10 input / $0.50 output per 1 M tokens | Same source; same check |
| Time to first token | ~1.5 s | **Assumption**, measure in Phase 2 |
| Output speed | Sonnet ~60 tokens/s, Haiku ~150 tokens/s | **Assumption**, measure in Phase 2 |
| Lambda | $0.0000167 per GB-second | AWS Lambda pricing (x86) |
| Thinking tokens | billed as **output** | Both models think before answering; assumed ~300–1,400 thinking tokens per call |

Three model options are compared:
- **A: Sonnet for every agent.**
- **B (mixed): Sonnet for the Analyst and Reviewer (the hard reasoning); Haiku for the Planner, Retriever and Writer.**
- **C: Haiku for every agent.**

---

## Budget decision: $0 out of pocket (Dec 15, 2026)

Sections 5–6 showed that paid Claude models break the budget, mostly because of the eval. **Decision:** $0 out of pocket. Each kind of work uses the cheapest option that's good enough (NFR-16, NFR-23):

| Work | Provider and model | Cost |
|---|---|---|
| Unit tests | recorded model responses, no calls | $0 |
| Day-to-day Phase 2 work | **Ollama** on the laptop; **Groq** free tier for speed | $0 |
| Evals (per-agent, smoke, full) | **OpenRouter `gpt-oss-120b`**, provider pinned, key limited to $2 | from the **$3 credit** |
| Cloud phases (4–8) | **Bedrock** on AWS credits, or OpenRouter | $0 out of pocket |

**Option D: `gpt-oss-120b` on OpenRouter** (~$0.04 input / ~$0.17 output per 1 M tokens; aggregator figures, Aug 2026: **check the live model page**):

| | Normal run | Bad run | Average (90/10) |
|---|---|---|---|
| Model cost | ~$0.003 | ~$0.007 | **~$0.003** |
| Full eval (90 runs) | | | **~$0.30** |
| **$3 buys** | | | **~1,000 runs ≈ 10 full evals** |

Monthly with tiered testing (~435 eval runs + your questions): **~$1.50**, so $3 covers **Phase 2** (weeks 3–7) with room to spare.

**Free tiers don't work for evals:** Groq's published limits for its larger models are ~8,000 tokens/min and ~200,000 tokens/day: ~5 runs a day, ~17 days per full eval, and a late Analyst retry (~15,000 tokens in one call) can't fit in one minute at all. Check your own limits at console.groq.com → Settings → Limits.

**What changes now that the budget is $0:** the limit is no longer dollars but **tokens per minute and per day**. That makes the token counts in section 3, the rules layer, and a fresh context after a send-back matter even more.

**To check (you):** the live `gpt-oss-120b` price on OpenRouter; your AWS credit balance (Billing → Credits); the model's speed (measure in Phase 2). Accuracy with `gpt-oss-120b` is unknown until the first eval (NFR-3).

---

## 2. Model calls per run

**Decision it feeds:** the run limits (NFR-12), and every time and cost estimate below.

| Agent | Normal run | Bad run (3 fixes + 1 send-back) | Worst case allowed by the limits | Why |
|---|---|---|---|---|
| Planner | 1 (**0** when the rules are sure) | 1 | 1 | one call returns the plan as JSON. **Since 2.5 (ADR-12), only when the rule-based planner is unsure: 4 of 26 eval questions** |
| Retriever | ~~2~~ **0** | ~~2~~ **0** | ~~2~~ **0** | planned: call 1 asks the catalog-search tool, call 2 picks tables. **Measured in 2.4: rules + catalog search find every needed table with no model (design.md ADR-11)** |
| Analyst | 2 | 8 | 15 | normal: write code → read the result. Bad: 1 + 3 fixes + 1 to finish = 5, then after the send-back 3 more. Worst: (1 + 3 fixes + 1) × 3 attempts |
| Reviewer | 1 | 2 | 3 | once per Analyst attempt |
| Writer | 1 | 1 | 1 | one call writes the report |
| **Total** | **~~7~~ 5** | **~~14~~ 12** | **~~22~~ 20** | |

**Check:** yes. Even the worst case the other limits allow (3 fixes, 2 send-backs) is **22 calls**, under the ~25 cap. So the 25-call cap is a **backstop**: it only triggers if a loop limit has a bug. Keep it.

*Updated Dec 18, 2026 (2.4): the Retriever needs no model, so 2 calls fewer per run. The time and cost tables below still assume the original 7 / 14 / 22; they are slightly high, which is the safe direction.*

**Insight:** the Analyst is 2 of 7 calls in a normal run but 8 of 14 in a bad one (2 of 5 and 8 of 12 without the Retriever's calls). **The fix-the-error loop is where runs get expensive.**

---

## 3. Tokens per call

**Decision it feeds:** cost per question, run time, and whether we hit the model's tokens-per-minute quota. Also whether retries need checkpoints or trimmed context.

| Agent | Input tokens per call | Output tokens per call (incl. thinking) | What's in the input |
|---|---|---|---|
| Planner | ~2,500 | ~1,000 | base prompt 1,500 + dictionary summary 800 + question |
| Retriever | ~~~2,000, then ~3,500~~ **0** | ~~~500 each~~ **0** | planned: prompt + plan, then the search results. **No model since 2.4 (ADR-11)** |
| Analyst (1st call) | ~5,000 | ~2,000 | prompt 2,000 + data-rule modules 800 + plan 400 + table schemas 1,500 |
| Analyst (each later call) | previous + ~2,500 (7,500, 10,000, 12,500, 15,000…) | ~1,500 | **everything before is resent**, plus the last code (~600) and its output or error (~1,000) |
| Reviewer | ~5,000 | ~1,000 | question + plan + code + results + rules |
| Writer | ~4,000 | ~2,000 | question + plan + result tables + definitions |

**Total tokens per run (normal):** input **~30,000** / output **~8,500**
**Total tokens per run (bad):** input **~100,000** / output **~19,000**

**Measured (Dec 17, 2026, step 2.2, qwen2.5-coder:7b, 10 hand-written plans):** the Analyst's first call is **~900–1,250 input tokens**, not ~5,000: it sees only the plan's tables, rules and definitions, not the whole dictionary. With the context budget a fix call is **~1,500–1,800** whatever the attempt number (latest code + trimmed error + one line per earlier error), instead of 7,500, 10,000, 12,500… Output is ~70–300 tokens (this model doesn't think). Two runs of the 10 plans: **16,000–23,000 input tokens in total, 3–7 fixes, 9–10 of 10 correct.** A bad Analyst run (1 + 3 fixes) is now ~6,000 input tokens, not ~50,000. Reasoning models (gpt-oss-120b) will add thinking tokens to the output: measure them with the eval profile.

**Insight: input grows with the square of the retries.** Each Analyst call resends all earlier calls, so n calls cost about 5,000 + 7,500 + 10,000 + … ≈ n²/2 steps. 5 calls already cost 50,000 input tokens: ~10× one call. The Analyst is ~75% of a bad run's tokens. **Decision:** after a send-back the Analyst starts a **fresh conversation** (plan + checkpoint + Reviewer feedback), not the whole history. That's also why checkpoints (4.6c) save money.

---

## 4. Time per run

**Decision it feeds:** can we meet 5 min p95 (NFR-6)? Which model to use? The Lambda timeout (max 15 min), the visibility timeout and heartbeat settings (4.6d).

One call ≈ time to first token + (output tokens ÷ output speed).

| Item | Option A (all Sonnet) | Option B (mixed) | How |
|---|---|---|---|
| Model calls, normal run | ~153 s | ~112 s | A: 7 × 1.5 s + 8,500 ÷ 60. B: Sonnet 4,500 ÷ 60 + Haiku 4,000 ÷ 150 + 7 × 1.5 s |
| Sandbox: cold start | ~5 s | ~5 s | container image with pandas: **assumption**, measure in 5.5 |
| Sandbox: each execution × count | 3 s × 2 = 6 s | 6 s | load 7 MB Parquet + group-by ≈ 1–3 s |
| Everything else (search, queue, database) | ~3 s | ~3 s | tens of ms each: small, as expected |
| **Total, normal run** | **~2.8 min** | **~2.1 min** | |
| **Total, bad run** | **~6.2 min** | **~5.5 min** | 14 calls, 19,000 output tokens, 8 executions |
| Worst case (22 calls) | ~10+ min | ~9.3 min | hits the 10-minute cap, which stops it |

**Check:** normal runs are within 2–3 min ✅. **Bad runs are over 5 min ❌.** p95 ≤ 5 min still holds if **fewer than 5% of runs are bad**; the eval will show whether that's true.

**Biggest term: output tokens**, mostly thinking. TTFT, the sandbox and AWS plumbing together are < 15% of the time. **What would change it:** lower thinking effort on fix-the-error calls (fixing a typo doesn't need deep thought), Haiku where quality holds, and the rules layer (fewer fixes).

**Settings this decides (for Phase 4):**
- Run cap 10 min → **Lambda timeout ~12 min** (cap + margin, under the 15-min maximum).
- Lambda requires the queue's visibility timeout to be **at least the function timeout** (~12 min), so SQS alone would notice a crash only after ~12 min. To meet "picked up within ~2 minutes" (NFR-10), the **lease lives in DynamoDB**, renewed by heartbeats every ~60 s (2-min lease), and a **sweeper** run every minute re-queues runs whose lease expired (4.6d).

---

## 5. Cost per run

**Decision it feeds:** meets $0.10 per question (NFR-15)? Which model? Is caching or the rules layer worth it?

| Item | A: all Sonnet (normal / bad) | B: mixed (normal / bad) | C: all Haiku (normal / bad) |
|---|---|---|---|
| Input tokens × input price | $0.059 / $0.195 | $0.036 / $0.172 | $0.003 / $0.010 |
| Output tokens × output price | $0.085 / $0.190 | $0.047 / $0.152 | $0.004 / $0.010 |
| Lambda (GB × seconds × price) | $0.002 / $0.004 | $0.002 / $0.004 | $0.002 / $0.004 |
| Everything else (SQS, DynamoDB, S3, API Gateway, logs) | < $0.0002 | < $0.0002 | < $0.0002 |
| **Total** | **$0.15 / $0.39** | **$0.085 / $0.33** | **$0.009 / $0.023** |
| **Average** (90% normal, 10% bad) | **~$0.17** | **~$0.11** | **~$0.01** |

Lambda: orchestrator 0.5 GB × ~165 s + sandbox 1 GB × ~11 s ≈ 95 GB-s.

**Check:**
- **A fails** $0.10 even on normal runs. **B passes on normal runs (~$0.085), and on average only with caching.** C is ~10× under.
- **The model bill dominates (>95%).** All of AWS together is ~2% (B) and only becomes visible with Haiku (C, ~20%).
- **Output costs more than input** in A and B: output is 5× the price per token, and thinking is output.
- **Prompt caching is worth it:** the Analyst resends the same prefix each call; cached input costs 1/20 of the price. Caching about half of B's Sonnet input brings a normal run to **~$0.07**. (Check that Bedrock supports caching for the chosen model.)
- **Insight:** Lambda is paid while the orchestrator **waits** for the model (~95% of its time). It's cheap here, but that's the "working vs. waiting" breakdown (6.3) in numbers.

**Decision:** start with **B (mixed)** plus caching. In Phase 2, run the eval **per agent** with Haiku vs. Sonnet: any agent where Haiku keeps the accuracy moves to Haiku. **Model choice is a measured cost-vs-accuracy trade-off, not a guess.**

---

## 6. Monthly cost

**Decision it feeds:** meets ~$0 idle and under $10/month (NFR-16)? How often can the eval run (CI, nightly)? Which resources are ruled out because they cost money when idle (e.g. NAT gateway, always-on databases)?

| Item | Value | Assumption |
|---|---|---|
| Questions per month (your use) | 60 → **~$6.60** | 2 a day × $0.11 (B) |
| Eval runs per month, **as planned** | ~4,000 runs → **~$450** ❌ | full eval = 30 questions × 3 repeats = 90 runs; nightly (30 × 90) + on every PR (~15 × 90) |
| Eval runs per month, **tiered** | ~435 runs → **~$48** (B) or **~$4** (C) | PRs: 5-question smoke test, 1 run each (75); full eval weekly, **only if something changed** (4 × 90) |
| Fixed cost when idle | **~$2** | 1 KMS key per environment ($1/month each × dev + prod). Lambda, SQS, DynamoDB on-demand, S3 (50 MB), API Gateway: ~$0 when idle |
| **Total per month** | **~$56 (B, tiered)**; ~$12 (C, tiered) | |

**Check: ❌ not under $10 with the eval as planned.** Your own questions are fine; **the eval is ~90% of the bill.** This is the biggest finding of the estimates.

**Ruled out because they cost money when idle:**
- **NAT gateway** (~$33/month each): the sandbox needs no internet anyway (NFR-11).
- **Interface VPC endpoints** (~$7/month each per AZ). Use the **free gateway endpoints** for S3 and DynamoDB. Keep the orchestrator (which calls Bedrock) **outside** the VPC, so it needs no Bedrock endpoint. Only the sandbox goes in the VPC.
- **OpenSearch Serverless / Bedrock Knowledge Bases** (minimum ~$100+/month): the catalog-search tool searches the small YAML dictionary in memory instead.
- Always-on databases or containers (RDS, ECS services): same reason as no Kubernetes.

**Decision:** split the eval into tiers (smoke test on PRs, full eval weekly when something changed, on demand before a release) and give the eval **its own budget line**.

---

## 7. Load (Little's law)

**Decision it feeds:** the orchestrator's concurrency limit (8.3), whether to request a higher Bedrock quota, and how big the queue backlog gets.

runs in progress at once = arrival rate × time per run

| Item | Value |
|---|---|
| Load test: 50 questions arriving within | ~1 minute (a burst) |
| Time per run | ~2.1 min (B, normal) |
| Runs in progress at peak (no limit) | **all 50** (50/min × 2.1 min ≈ 105 > 50, so every one is still running) |
| Tokens per minute, one run | ~38,500 tokens ÷ 2.1 min ≈ **18,000/min**; ~3.3 requests/min |
| Tokens per minute at peak (50 runs) | **~900,000/min**; ~170 requests/min |
| Bedrock quota for the chosen model | **to look up** in Service Quotas (tokens/min and requests/min, per model and region). Also check whether Bedrock counts output tokens several times against the quota, or reserves `max_tokens` when a request starts: either makes the real demand several times higher |

**Check:** almost certainly **yes, the peak exceeds a new account's quota.** That's the first bottleneck, and it's what Phase 8 is about.

**What happens to the extra requests:** without a limit, all 50 runs call Bedrock, most get **throttled**, retry, and run slow or fail. With a limit, the queue holds the rest:
- **Concurrency limit ≈ quota ÷ tokens per run per minute.** Example: a 200,000/min quota ÷ 18,000 ≈ **10 runs at once** (reserved concurrency on the orchestrator).
- **Draining the backlog:** throughput = 10 ÷ 2.1 min ≈ **4.8 runs/min**, so the 50th run finishes after ~**11 min**. NFR-7 holds ("all complete, none lost; may take longer"). The queue keeps messages for days, so the backlog is safe.
- Little's law applied backwards: **the quota sets throughput, and the queue turns a burst into waiting instead of failures.** That's backpressure.

Note: during the load test, runs wait ~9 min in the queue, so p95 (NFR-6) should be measured from **when the run starts**, or only under normal load. Say which in the requirement.

---

## 8. Summary

| Requirement | Estimate | Meets it? | If not, what changes |
|---|---|---|---|
| NFR-12: 1 GB sandbox | 254 MB data + ~280 MB working room | ✅ | load text as `category` |
| NFR-12: ~25 calls | 7 normal, 14 bad, 22 worst | ✅ | 25 stays as a backstop |
| NFR-6: p95 ≤ 5 min | 2.1 min normal, 5.5 min bad (B) | ⚠️ only if < 5% of runs are bad | less thinking on fix calls; rules layer; fresh context after send-back |
| NFR-15: < $0.01 per question | ~$0.003 average (D, `gpt-oss-120b`) | ✅ (if accuracy holds) | Claude options cost $0.01–0.17; choose per agent from the eval |
| NFR-16: $0 out of pocket, ~$0 idle | ~$1.50/month from the $3 credit (D, tiered); AWS ~$2/month from credits | ✅ | tiered tests, key spending limit, free tools for daily work |
| NFR-7: 50 at once, none lost | ~900K tokens/min at peak | ⚠️ depends on quota | concurrency limit from the quota; queue absorbs the burst |

**Biggest risk found:** **the eval's cost**, not the user's questions. Running 90 runs nightly plus on every PR costs ~$450/month with option B. Second: Bedrock quotas at peak load.
**What I'd change in the design because of it:**
1. Tiered eval: smoke test on PRs, full eval weekly and only when something changed, with its own budget.
2. Start with mixed models (B) + prompt caching; let the per-agent eval move agents to Haiku.
3. After a send-back, the Analyst starts a fresh conversation from the checkpoint (input grows with the square of the retries).
4. Orchestrator concurrency limit set from the provider's quota; a DynamoDB lease with heartbeats + a sweeper for fast crash recovery.
5. No NAT gateway, no interface endpoints, no OpenSearch; orchestrator outside the VPC.

### What the rules layer should save (to verify by NFR-17, rules on vs. off)

| Rule | Saves | Estimate |
|---|---|---|
| Early exit for unanswerable questions | 6 of 7 calls on those runs | if ~15% of questions: ~13% of total cost |
| Column-existence check before running code | ~1 fix-the-error loop in some runs | fewer bad runs → lower p95 and average cost |
| Prompts assembled from modules | unused rule text | ~20–30% fewer input tokens per call |
| Number-grounding check | no model calls; prevents wrong answers | accuracy, not cost |

### Requirement changes these estimates suggested (applied Dec 15, 2026)
- **NFR-15:** now < $0.01 per question, averaged, with the chosen models.
- **NFR-16:** now $0 out of pocket: free tiers, the $3 OpenRouter credit and AWS credits, with spending limits.
- **NFR-23 (new):** each agent's model is set in config, so the provider can change without code changes.
- **NFR-6:** measure p95 from when a run starts, under normal load.
- **NFR-22:** tiered tests; the full eval runs weekly when something changed, not nightly.
