# Requirements guide: the 30 questions, answered

For each question:
- **For this project:** a suggested answer. Rephrase it in your own words before it goes into `requirements.md`.
- **In general:** how to think about this question on *any* project, so you can answer it yourself next time.

Numbers marked *(to confirm)* are reasonable starting guesses. Step 0.2 (estimates) and your first eval runs will confirm or change them.

---

## Part A: Universal questions (any project)

### Users and purpose

**Q1. Who is the user? How many in version 1?**
- **For this project:** One user: you, acting as a business person who asks questions about the store's sales. No sign-in in v1.
- **In general:** Name the user type and a realistic count. "Everyone" is never an answer. The number of users drives almost everything else: one user means no sign-in, no scaling worries and no multi-tenancy.

**Q2. What problem does it solve? What would they do without it?**
- **For this project:** Answering data questions without waiting for an analyst, with answers that can be trusted and checked. Without it, they'd wait for an analyst, or ask a chatbot and get a confident, possibly wrong answer.
- **In general:** The "without it" answer tells you what you must beat. Here, you must be **faster than an analyst** and **more trustworthy than a chatbot**. That second part is why correctness and transparency dominate this project.

### Functional: what it does

**Q3. What does the user give the system, and in what form?**
- **For this project:** One question in plain English, as text, through an API. One question per request, about the Online Retail II data only.
- **In general:** Pin down the input's form (text, file, form fields), its limits (length, language) and its scope. Vague inputs lead to vague systems.

**Q4. What do they get back straight away?**
- **For this project:** A run ID and the status "queued", in under a second or two.
- **In general:** If the work takes more than a few seconds, return an ID immediately and do the work in the background (the asynchronous pattern). If it takes under ~1 second, just return the answer directly. This question decides whether you need a queue.

**Q5. How do they find out what's happening while they wait?**
- **For this project:** They check the status by run ID: queued → planning → finding data → analyzing → reviewing → writing report → done (or failed / can't answer).
- **In general:** The options are **polling** (the user asks "done yet?"), **push** (webhooks, WebSockets, email) or nothing. Polling is the simplest and fine for one user. Push is better for many users or a live UI, but more complex.

**Q6. What do they get at the end? What must it contain?**
- **For this project:** A link to a report containing: the answer in 1–2 sentences, a supporting table, a chart, the definitions and assumptions used, the code that produced the numbers, and limitations.
- **In general:** List the output's contents explicitly. Each item becomes something to build and to check.

**Q7. What happens when the request can't be fulfilled?**
- **For this project:** Two cases: **(a) Can't be answered from the data:** the system says so and explains why (e.g. "no cost data, so profit can't be calculated"). **(b) The system failed** (error, limit reached): status "failed" with a clear reason, never a partial or made-up answer.
- **In general:** Always separate "the request is impossible" from "the system broke". Users need to know which one happened, and you monitor them differently.

**Q8. Can the user do anything else?**
- **For this project:** v1: submit, check status, get the report. **Not in v1:** cancelling a run, listing past runs, follow-up questions. To retry, the user submits the question again.
- **In general:** Every extra action is more to build and test. Decide each one deliberately and write down the ones you're leaving out.

### Non-functional: how well

**Q9. Performance: how long can one run take?**
- **For this project:** Typical run 2–3 minutes; **95% of runs within 5 minutes** *(to confirm)*; a **hard stop at 10 minutes**, after which the run fails with a reason.
- **In general:** Give a **typical** figure, a **p95** figure (95% of requests finish within this) and a **hard limit**. Averages hide slow outliers; p95 doesn't. Base the numbers on what the user will tolerate, not on what's easy.

**Q10. Scale: how many requests at once?**
- **For this project:** v1: a few at once (just you). Must handle **50 submitted at once** without losing any (the Phase 8 load test); they can queue and take longer. Be able to **explain** what changes at 10× and 100×, without building it.
- **In general:** Separate *what you build for now* from *what you design for later*. Over-building for scale you don't have is a common and expensive mistake.

**Q11. Reliability: what if something fails partway?**
- **For this project:** Temporary failures (throttling, timeouts) are **retried with backoff**. A run that keeps failing ends as "failed" and lands in a **dead-letter queue** for inspection. **No run is lost**, and **no run is processed twice**.
- **In general:** Answer three questions: Can work be lost? Can it be done twice? Where do permanently failed items go? "Done twice" matters most when the work has side effects (payments, emails). Here it would mostly waste money.

**Q12. Security: what must never happen? Who can use it?**
- **For this project:** The AI-generated code can't reach the internet, can't change the data, and can only write to the reports area. Every component has only the permissions it needs. Reports aren't public; links expire. No permanent AWS keys on the laptop or in GitHub. Only you can call the API.
- **In general:** List what to protect (data, secrets, money), from what (outsiders, buggy code, the AI itself) and who's allowed in. Then apply **least privilege**: every part gets only what it needs.

**Q13. Cost: per request, idle and monthly?**
- **For this project:** **Under $0.10 per question** (target ~$0.05) *(to confirm)*; **~$0 when idle**; **under ~$10/month** at your usage, within your AWS credits.
- **In general:** Separate **fixed cost** (paid even when idle: servers, NAT gateways) from **variable cost** (per request: LLM calls, Lambda time). For low-usage projects, keep fixed cost near zero. That's why serverless fits here.

**Q14. Observability: what must you see?**
- **For this project:** For every run: status, every step with its timing, LLM calls with tokens and cost, sandbox runs, Reviewer rejections, rule-check results. Overall: success rate, p95 time, cost per run, accuracy over time. Alerts by email for failed runs, dead-letter items and rising cost.
- **In general:** Ask: *if something goes wrong, what will I need to know to fix it?* Then make sure it's recorded. Per-request detail (traces) plus a few overall numbers (metrics) covers most projects.

**Q15. Maintainability: rebuild and change safely?**
- **For this project:** All infrastructure is defined in code (Terraform) and can be destroyed and rebuilt with one command. Every change runs tests and the accuracy eval automatically; deploys happen automatically on merge.
- **In general:** If it can only be rebuilt by memory or console clicks, it isn't maintainable. Automated tests and deploys are what make changes safe.

### Scope

**Q16. What's not in version 1?**
- **For this project:** Users uploading their own data; other datasets; follow-up conversation; interactive dashboards; multiple users and sign-in; alerts to other people; cancelling runs; a web UI (the API is enough).
- **In general:** This list is as important as the requirements. Anything not on it will creep in.

**Q17. Fixed constraints?**
- **For this project:** AWS (free credits until ~late April 2027); Bedrock for models; one dataset; 5–10 hours a week; done by ~mid-April 2027; one person.
- **In general:** Constraints are decided for you (budget, deadline, team, existing tools). Write them down so design choices respect them.

---

## Part B: Specific to this project (AI and data)

### Correctness

**Q18. Where must every number come from?**
- **For this project:** From code executed on the real data in the sandbox. Never from the LLM's own knowledge or text.
- **In general (AI projects):** Decide what the LLM may *produce* (plans, code, wording) versus what must come from a *source of truth* (data, documents, APIs). This is the most important line in any AI system.

**Q19. Which data rules must every answer follow?**
- **For this project:** Cancellations (invoices starting with "C") are excluded from sales; negative quantities are returns; rows with no customer ID are excluded from customer-level answers and the count is reported; postage, fees and adjustments aren't products.
- **In general:** Every dataset has traps. Find them early, write them down, and turn them into tests.

**Q20. How do you know it's accurate? What's the target?**
- **For this project:** The 30-question test set, scored automatically. Target: **at least 85% (26/30) correct** *(to confirm after the first runs)*, and **all unanswerable questions refused correctly**.
- **In general (AI projects):** No test set means no idea of quality. Set a target before you start, so "good enough" isn't decided by how you feel.

**Q21. What if two reasonable definitions exist?**
- **For this project:** Use the definition from the **approved definitions list** (e.g. "order value excludes returns"), and **state it in the report's assumptions**. If the list doesn't cover it, pick the most standard one and state it.
- **In general:** Ambiguity is unavoidable. The requirement is that it's **resolved consistently and visibly**, never silently.

### Hallucination and trust

**Q22. How do you prevent made-up numbers, columns or assumptions?**
- **For this project:** Every number in the text must appear in the sandbox output (an automatic check). Every table and column used must exist in the data dictionary (an automatic check). All assumptions are listed in the report. A Reviewer checks every analysis before it's reported.
- **In general (AI projects):** Write the requirement as something **checkable** ("every number appears in the output"), not as a hope ("the AI shouldn't hallucinate").

**Q23. What must the report show so a person can verify it?**
- **For this project:** The code, the definitions and assumptions, the supporting table, and the limitations (e.g. rows excluded and why).
- **In general:** For anything people need to trust, show your working. This is called **traceability**.

**Q24. When must it refuse rather than answer?**
- **For this project:** When the data can't support the answer (no cost, profit, margin, customer age or marketing data; dates outside Dec 2009 – Dec 2011), or when the question isn't about this data. The refusal must give the reason.
- **In general (AI projects):** Systems tuned to always answer will make things up. Specify *when* refusing is the correct behavior, and test for it.

### AI-written code

**Q25. What must generated code never be able to do?**
- **For this project:** Reach the internet; change or delete the data; write anywhere except the reports area; run longer than its time limit; use more memory than its limit.
- **In general:** Treat AI-generated code like code from a stranger. Enforce limits **in the infrastructure**, not just in the prompt.

**Q26. What limits apply to every run?**
- **For this project:** *(to confirm in step 0.2)*
  - Each sandbox execution: **30 seconds**, **1 GB memory**
  - Analyst fix-the-error retries: **at most 3** per attempt
  - Reviewer send-backs: **at most 2**, then the run fails with the Reviewer's reason
  - **At most ~25 model calls** and a **token cap** per run
  - Whole run: **10 minutes**
- **In general:** Any loop involving an AI needs a hard upper bound. Otherwise one bad run can loop until it costs real money.

### Quality over time

**Q27. What must happen before a change is deployed?**
- **For this project:** Any change to code, prompts, prompt modules, rules or models must pass the tests and the eval. It's **blocked if accuracy drops** below the current score.
- **In general (AI projects):** Prompts and rules are code. They need the same gate as code.

**Q28. How often is quality measured?**
- **For this project:** On every change (CI), plus nightly. Each question runs **2–3 times** because answers can vary. Scores are stored and shown over time.
- **In general:** Measure on every change (to catch your own mistakes) and on a schedule (to catch drift you didn't cause, like model updates).

### Cost of AI

**Q29. Maximum acceptable cost per question?**
- **For this project:** Under $0.10 *(to confirm)*. The run limits (Q26) cap the worst case.
- **In general:** For LLM systems, cost per request is driven by **number of calls × tokens per call × model price**. Each of those can be reduced: fewer calls (rules), fewer tokens (smaller prompts) and cheaper models for easy steps.

**Q30. How will you know what the rules layer saves?**
- **For this project:** Run the eval with the rules on and off, and compare accuracy, cost and time per question.
- **In general:** Any feature you add "to improve X" needs a before-and-after measurement. Otherwise it's just a claim.

---

## Draft requirements (from the answers above)

Rewrite these in your own words before they go into `requirements.md`.

### Functional
- **FR-1:** The user submits a question in plain English and immediately receives a run ID. *(Q3, Q4)*
- **FR-2:** The user can check a run's status by its ID, including which stage it's in. *(Q5)*
- **FR-3:** When done, the user gets a link to a report with the answer, a table, a chart, assumptions, the code and limitations. *(Q6, Q23)*
- **FR-4:** If a question can't be answered from the data, the system says so and gives the reason. *(Q7, Q24)*
- **FR-5:** If a run fails, its status shows "failed" with a reason; no partial answer is shown. *(Q7)*
- **FR-6:** When a question has more than one reasonable definition, the system applies the approved one and states it in the report. *(Q21)*

### Non-functional
- **NFR-1 (correctness):** Every number in a report comes from code executed on the data. *(Q18, Q22)*
- **NFR-2 (correctness):** All data rules are applied to every answer. *(Q19)*
- **NFR-3 (accuracy):** At least 85% of test questions answered correctly, and all unanswerable ones refused. *(Q20)*
- **NFR-4 (no hallucination):** Numbers, tables and columns in the output are automatically verified against the sandbox output and the data dictionary. *(Q22)*
- **NFR-5 (performance):** 95% of runs finish within 5 minutes; every run stops by 10 minutes. *(Q9)*
- **NFR-6 (scale):** 50 questions submitted at once are all completed, with none lost. *(Q10)*
- **NFR-7 (reliability):** Temporary failures are retried; no run is lost or processed twice; failed runs are kept for inspection. *(Q11)*
- **NFR-8 (security):** Generated code can't reach the internet, change the data or write outside the reports area. Each component has least-privilege access. No long-lived credentials. *(Q12, Q25)*
- **NFR-9 (limits):** Every run has caps on steps, retries, tokens and time. *(Q26)*
- **NFR-10 (cost):** Under $0.10 per question; ~$0 when idle. *(Q13, Q29)*
- **NFR-11 (observability):** For any run, its timing and cost per step are visible; alerts are sent for failures and rising cost. *(Q14)*
- **NFR-12 (maintainability):** All infrastructure can be rebuilt from code with one command. *(Q15)*
- **NFR-13 (quality gate):** No change to code, prompts, rules or models deploys if accuracy drops. *(Q27, Q28)*

### Out of scope for v1
*(Q16)* User-uploaded data, other datasets, follow-up conversation, dashboards, multiple users and sign-in, a web UI, cancelling runs, alerts to other people.

### Constraints
*(Q17)* AWS with free credits until ~late April 2027; Bedrock; one dataset; one person at 5–10 hours a week; finish by ~mid-April 2027.
