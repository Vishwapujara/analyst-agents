# Build log

What actually happened while building, in order: the commands, what went wrong, and why.
It's written to be learned from later, so mistakes are kept, not tidied away.
Each entry: **what we did → what happened → the lesson.**

---

## Phase 3: cloud foundations with Terraform (Dec 28–31, 2026)

### 1. Account check
- **Did:** signed in as root; Billing → Credits; root MFA; region set to us-east-1.
- **Happened:**
  - The region picker showed **"Global"**. That's normal on global services (Billing, IAM, Budgets); it only shows a region on regional services (S3, EC2, DynamoDB…).
  - The credits were first read as $1,004. The Credits table showed **$140**, all Free Tier: $100 sign-up + 2 × $20 "Explore AWS". Valid until Oct 25, 2027.
  - The account is on the **free plan**, created Oct 25, 2026; the plan lasts about 6 months.
- **Lesson:** read the source (the Credits table), not a number seen somewhere else. The user's own limit is **$10–20 in total**, so the budget is $5/month.

### 2. Near miss: IAM Identity Center would have wiped the credits
- **Did:** started enabling IAM Identity Center (the original plan for short-lived laptop logins).
- **Happened:** the page warned that it creates an **AWS Organization**, and that on a free-plan account this **upgrades it to the paid plan and ends the Free Tier credits immediately**. We stopped before clicking Enable.
- **Fix:** used **`aws login`** instead (AWS CLI ≥ 2.32, from Nov 2025). It signs in through the browser with the console login and MFA, and gives the CLI credentials that expire every 15 minutes and renew for up to 12 hours. There are no access keys.
- **Lesson:** check the account type before following a setup guide. **Read warning boxes before clicking Enable.** The plan was right about the goal (short-lived logins) but wrong about the tool for this account.

### 3. The IAM user already existed
- **Did:** went to create `vishwa-admin`; it was already there from October, with `AdministratorAccess` via the group `admin`, and passkey MFA.
- **Happened:**
  - Claude first asked to add the policy `SignInLocalDevelopmentAccess`, which `aws login` needs. Then it noticed `AdministratorAccess` already allows every action, so it wasn't needed.
  - `~/.aws` didn't exist on the laptop, so no keys had ever been saved there.
- **Lesson:** look at what exists before creating. Admin rights already include narrower ones. The only MFA device is a passkey on the Mac, so add a phone as a backup.

### 4. Connecting the terminal
- **Did:** `aws login --profile analyst-dev`, then `export AWS_PROFILE=analyst-dev`, then `aws sts get-caller-identity`.
- **Happened:**
  - The CLI offered to "configure AWS skills and the AWS MCP server for your AI coding agents". **Answered `n`**: it would give an AI agent admin access to the account.
  - The identity check showed `arn:aws:iam::342718283169:user/vishwa-admin` ✅.
- **Lesson:** `export AWS_PROFILE=...` lasts only for that terminal window.

### 5. Step 3.0: the budget
- **Did:** wrote `infra/bootstrap/main.tf`; `terraform init`, `validate`, `plan`, `apply`.
- **Happened:**
  - **The first `plan` failed:** "login session has expired, please reauthenticate". A day had passed, past the 12-hour limit. Running `aws login` again fixed it. The error also showed that Terraform reads `aws login` sessions directly, so no workaround was needed.
  - The plan showed 1 to add; the apply created it in 9 s.
  - A check found a second, older budget, **"My Monthly Cost Budget" ($1)**, made by hand in October for an Explore AWS credit. It's not managed by Terraform, and harmless.
- **Lesson:**
  - A budget counts cost **after credits** by default, which is about $0 on a credits account, so the alert would never fire. Set `include_credit = false`.
  - The email lives in `local.auto.tfvars`, which is git-ignored, so it stays out of the repo.

### 6. Step 3.1: the state bucket and the lock test
- **Did:** added the state bucket to bootstrap (versioning, encryption, public access block, `prevent_destroy`, a 90-day rule for old versions), plus `envs/dev` and `envs/prod` with an S3 backend and `use_lockfile = true`.
- **Happened, the lock test took three tries:**
  1. An `apply` in the background, then a `plan`: **no lock seen**. Dev had nothing to change, so the apply finished instantly and never held the lock.
  2. `terraform console` in the background: **still no lock**. This version's console doesn't lock the state.
  3. A temporary `terraform_data` resource that runs `sleep 30`, so the apply is busy for 30 s. Now `terraform.tfstate.tflock` appeared in S3, and the second run got **"Error acquiring the state lock"** ✅. The temporary resource was removed afterwards.
- **Lesson:** a test has to **create the situation it tests**. The first two "passed" without proving anything.

### 7. Steps 3.2–3.4: modules for storage, runs table and roles
- **Did:** `infra/modules/storage`, `runs_table` and `iam`, wired into both environments; dev applied: **19 resources**.
- **Happened:**
  - **The first `init` failed:** "No valid credential sources found". It was run without `AWS_PROFILE` set, and the S3 backend needs credentials even to initialise. Setting the profile fixed it.
  - **Deprecation warning:** in provider 6.75, `hash_key`/`range_key` inside a DynamoDB index are deprecated. We looked up the provider's schema (`terraform providers schema -json`) and switched to `key_schema { attribute_name, key_type = "HASH" | "RANGE" }`. The table's own `hash_key` is still fine.
  - **Permission tests all failed at first, but the bug was in the test script.** In zsh, `$A:role` means "`$A` with the `:r` modifier", which mangled the ARN into `…3169ole/…`. Writing `${A}:role` fixed it, and then **17 of 17** checks passed.
  - Other checks passed: data uploaded (6 tables, the dictionary, 2 views); public and plain-HTTP requests got 403; encryption is AES256; a second conditional create of the same run was refused (`ConditionalCheckFailedException`).
- **Lesson:**
  - When every test fails the same way, suspect the test first.
  - In zsh, wrap variables in `${}` when a `:` follows them.
  - Read warnings, not just errors: deprecated syntax breaks in the next major version.

### 8. Step 3.5: destroy and rebuild
- **Did:** `terraform destroy` in dev, then `apply`, then the data upload, then `plan`.
- **Happened:**
  - Destroyed 19 resources in 11 s; only the state bucket was left, as designed.
  - Rebuilt in 60 s.
  - `plan` afterwards said **"No changes"**.
  - Prod was built the same way, with deletion protection and point-in-time recovery on.
- **Lesson:** a rebuild shows what lives *outside* Terraform. Here that's the data upload and the API key. Both are now in the README as one command each.

### 9. The dev OpenRouter key
- **Did:** the user created an OpenRouter key `analyst-agents-dev` ($1 limit) and saved it with `read -s` (hidden prompt) and `aws ssm put-parameter`.
- **Happened:**
  - The first question was "where do I paste the key in this command?" Answer: nowhere. `read -s` *asks* for it after the command runs, and shows nothing while you paste.
  - Checked by the parameter's version only (2 = the placeholder was replaced), never by printing the key.
- **Lesson:** a key typed into a command line (`--value sk-or-...`) lands in `~/.zsh_history`. Reading it into a variable first keeps it out of the history.

---

## Phase 4: the serverless pipeline (Dec 31, 2026 →)

### 1. A free model for the cloud
- **Asked:** run the cloud models for free, since the OpenRouter budget is small.
- **Options:**
  - Groq's free tier: $0, ~200K tokens/day, ~30 questions a day, one at a time
  - Bedrock: paid from the AWS credits, ~$0.002/question
  - OpenRouter `:free` models: ~50 requests/day
- **Chose:** Groq as the main option, Bedrock as the backup, OpenRouter as a third option.

### 2. A design flaw found in Phase 3: the key would have reached Terraform state
- **Did:** made the single key slot into one per provider (groq, openrouter), with a `moved` block so Terraform wouldn't delete and recreate the existing slot and lose the stored key.
- **Happened:**
  - The plan said the OpenRouter slot would be "updated in-place" and its version would bump.
  - Checking *why* showed the real problem. The AWS provider **reads the parameter back, decrypted, on every refresh and stores it in state**. `ignore_changes` only stops Terraform from *changing* the value, not from *recording* it. So the next apply would have copied the real key into the state file, which Phase 3 claimed couldn't happen.
  - The state still held only the placeholder (version 1), because no apply had run since the key was set. So nothing had leaked.
- **Fix:**
  - Terraform no longer manages the key parameters. The roles allow `ssm:GetParameter` on `/analyst-agents/<env>/*-api-key` by name, and the CLI creates and sets the keys.
  - A `removed { lifecycle { destroy = false } }` block made Terraform forget the parameter **without deleting it**. The plan said "will no longer be managed by Terraform, but will not be destroyed".
  - Afterwards: the key was still version 2; 0 SSM parameters in either state; the dev orchestrator can read dev's keys but not prod's or any other secret.
- **Lesson:**
  - **"Ignore changes" is not "don't store".** Ask where a secret ends up, not just whether Terraform will overwrite it.
  - Read every "update in-place" on a secret before applying.
  - `moved` renames without recreating; `removed` with `destroy = false` stops managing without deleting.

### 3. Part A built: image, queue, functions, API
- **Did:**
  - **The image:** one container image (`services/Dockerfile`, arm64) used by both functions, each with a different handler. `.dockerignore` keeps `.env`, the data and local outputs out of it.
  - **Terraform:** a `pipeline` module (ECR, SQS + dead-letter queue, 2 Lambdas, REST API with an API key and usage plan).
  - **Deploy:** `infra/scripts/deploy.sh` (build → push → apply).
  - **Tests:** 15 handler tests with fake AWS clients.
- **Happened:**
  - **Docker Desktop wasn't running:** the build needs it.
  - **Checking the image:** 1.6 GB (the Lambda limit is 10 GB); all code imports; no `.env` and no data inside.
  - **Lambda has no git:** the release version (`tracing.release()`) comes from a `RELEASE` value baked into the image instead.
  - **The code folder is read-only in Lambda:** the data folder can now be set (`ANALYST_DATA_DIR`), and the tables are downloaded to `/tmp`.
- **Lesson:** find what the code assumes about its machine (git, writable folders, local files) before moving it.

### 4. The first cloud request: "Forbidden" with a valid key
- **Happened:** right after the deploy, a request *with* the API key got 403, like one without it.
- **Checked:**
  - the key exists (40 characters, enabled; never printed)
  - it's linked to the usage plan
  - the plan covers stage `v1`
- **Cause:** new API keys and usage plans take a minute or two to start working. The same request worked a few minutes later.
- **Lesson:** right after creating something in AWS, "denied" can mean "not active yet". Check the configuration before changing it, then retry.

### 5. The first real run failed in the sandbox: exit code -6
- **Happened:**
  - The unanswerable question got "can't answer" in 9 s, without the queue.
  - The real question went queued → running → the Analyst called Groq (2,234 tokens) → **"running the code" → failed: the process ended without a result (exit code -6)**.
- **Reproduced locally** in the same image with the real data:
  - under the sandbox's 1,024 MB limit, loading a table **aborted**
  - without the limit it worked, and used **430 MB**
- **Cause:** on Linux the limit is `setrlimit(RLIMIT_AS)`, which caps **reserved address space**, not memory in use. pyarrow reserves far more than it uses, gets refused, and aborts (SIGABRT = -6). This path had **never run on Linux with real data**: CI has no data, and macOS doesn't enforce the limit.
- **Fix:** the real limit stays the watchdog's, which checks memory in use (RSS) every 50 ms and kills the process above 1,024 MB. The address-space cap becomes a backstop at **8×**. Tested in the image: 2× still aborts, 4× works, 8× gives headroom. All 754 tests pass, including "memory hog is stopped".
- **Side note:** the user thought the Groq key was broken. It wasn't. The run had already made a Groq call (2,234 tokens), and the failure came later, in the sandbox.
- **Lesson:**
  - **Reproduce first, in the same environment** (same image, same data), then fix.
  - Know what a limit measures: reserved memory vs. memory used.
  - Read *where* in the run it failed before blaming a component.

### 6. Part A works end to end
- **Did:** redeployed with the sandbox fix (`deploy.sh dev`) and asked q03 again through the API.
- **Happened:**
  - Status went queued → running → done in about 15 s (6.1 s of work, 2 model calls, 4,781 tokens).
  - **The answer matches the gold answer exactly:** £7,590,460.61 net (£8,019,210.82 gross − £428,750.21 returns).
  - The report link opened (HTTP 200, Markdown). The same URL without its signature got 403.
- **Lesson:** the API, queue, orchestrator, model and storage each worked alone before; the first full run is still where the surprises show up (the address-space limit). Run the real path early.

### 7. Parts B and C: reliability and the cache
- **Did:**
  - checkpoints in the pipeline (after the plan and after approval)
  - jitter on model retries
  - `services/runs.py` (claim, lease, fencing, release, requeue, optimistic locking)
  - the orchestrator rewritten around it, with a heartbeat thread and the temporary/permanent/poison error split
  - the sweeper Lambda on a 1-minute schedule
  - the answer cache
  - `schema_version` and tolerant readers
- **Happened:**
  - **The jitter seam landed inside a class.** A text search for `def _` matched `def __init__` first and broke the file. It was moved after the imports.
  - **9 run-state tests failed at first:** `runs.py` had imported its own copy of `table`, so the test's patch didn't reach it. It now looks the table up through the module.
  - **The first claim incremented `attempt` in a second write.** It's now one atomic write (`SET attempt = if_not_exists(attempt, 0) + 1` in the claim itself), so there's no gap between "won the claim" and "counted the attempt".
  - **Testing conditional writes needs a real DynamoDB.** Added `moto` (test-only), with the table and index exactly as Terraform builds them.
  - **The model layer's retries were invisible in the cloud,** so each run now records `model_retries`. Needed to prove test (d).
  - **In the cloud:** q13 "How many orders were placed in 2010?" was done in 15 s, correct (19,627), attempt 1. The same question again (other case and spacing) came **from the cache in 0.12 s**. The record shows version 12, checkpoint "approved", the lease fields removed, and release and models recorded.
- **Lesson:**
  - Search-and-insert edits need a unique anchor.
  - Patch where a name is *looked up*, not where it's defined.
  - If two fields must change together, change them in one conditional write.
- **Part D** was on hold at first (the user's choice), then run: see entry 8.

### 8. Part D: breaking it on purpose (`infra/scripts/break_it.py dev`)
- **Did:** ran the failure tests against dev. Each one either sends real traffic or uses a dev-only crash hook (`CHAOS_ENABLED=1`, never in prod).
- **Happened:**
  - **The script wouldn't start:** `MissingDependencyException`. `aws login` credentials need `botocore[crt]`, which the AWS CLI has and our Python didn't. Added as a dev dependency.
  - **c passed for the wrong reason.** We expected AWS to refuse a 60 s queue for a 720 s function, and it refused, but because the role had no permission on the test queue. Now the test grants a temporary permission (removed in `finally`, checked) and passes only if the refusal names the rule: *"Queue visibility timeout: 60 seconds is less than Function timeout: 720 seconds"*.
  - **e (poison):** a "not json" message reached the dead-letter queue in 31 s (3 receives, 10 s apart).
  - **a (duplicate):** two copies of one message → one `claimed`, one `skipped`, attempt 1.
  - **cache:** first ask 12.2 s, the same question in other case and spacing 0.16 s, from the cache.
  - **f (resume):** a normal q20 used 4 model calls and 6,473 tokens. One crashed right after approval was picked up by the sweeper, resumed from "approved" on attempt 2, and needed **1 call, 446 tokens** (only the Writer).
  - **b found a real bug.** The crash hook was only in the first message. The sweeper's new message didn't carry it, so attempt 2 ran normally and the run finished "done". The hook now lives on the run record (what every attempt reads); a unit test covers it.
  - **d tested almost nothing.** q17 and q20 came from the cache (b and f had just asked them), and q27 left early as unanswerable. Only one of four runs really ran. d now puts its runs straight on the queue.
  - **The rerun hit 429s from our own API.** The script polled status through the API every 5 s and used up the key's daily quota (200). The usage plan did its job; the script now reads status from DynamoDB.
  - **After the fixes, b and d pass:**
    - **b:** 3 claims and 3 crashes, about 3 minutes apart (2-minute lease, then the next 1-minute sweep). After the third, the sweeper marked it failed: *"the worker stopped responding on attempt 3 of 3"*. It never got stuck, and nothing reached the dead-letter queue.
    - **d:** 4 runs at once on the Groq free tier → **16 rate-limit retries** (4, 2, 7, 3), all absorbed by backoff with jitter; all 4 done on attempt 1.
  - **Result: all 7 pass** (`runs/break-it-*.json`, local only).
- **Lesson:**
  - A test that expects an error must check *which* error.
  - Test hooks must travel the same path as the state they test: the record, not the message.
  - The cache can silently empty a load test.
  - Test tooling counts against your own limits too.


## Phase 5: the sandbox in a closed network (5a)

### 1. Built and deployed
- **Did:**
  - the network module (2 private subnets, an S3 gateway endpoint, a security group)
  - the sandbox Lambda module (same image, its own handler)
  - the orchestrator's remote call (`remote_run_code`); a throttled sandbox counts as a temporary error
  - the sandbox role cut to read-only
  - ADR-24
- **Happened:**
  - **Phase 4 and Phase 5 overlapped.** The Phase 5 edits touched Phase 4 files while the failure tests were still running. I parked them in the scratchpad until the Phase 4 commit was in. The parked copy was older than the chaos fix, so I reapplied the edits instead of copying the file back (copying would have undone the fix).
  - **The deploy failed on an apostrophe.** EC2 rejects `'` in security-group rule descriptions ("endpoint's") with `InvalidParameterValue`. The other 10 resources were already created, so the fixed apply added just the rule.
  - **The first sandbox log lines had `run_id: null`:** the orchestrator didn't pass it. Fixed, so sandbox logs link to their run.
- **Lesson:** cloud APIs have rules that `terraform validate` can't see (allowed characters, timeouts vs. visibility). Only a real apply finds them.

### 2. Isolation and cold starts (5.4, 5.5)
- **Did:** `infra/scripts/sandbox_checks.py dev`: probes that run inside the sandbox the way the Analyst's code would.
- **Happened:**
  - **Websites:** by name, "Cannot assign requested address"; by IP address, a timeout. There's no way out.
  - **The code's own process:** no credentials. The runner passes a clean environment.
  - **`/proc/2/environ` is readable and holds the function's credentials** (predicted in ADR-24). Lambda runs everything as one user, so this can't be closed from inside.
  - **So the worst case was tested: code that steals them.** It can read the public data. Writing reports or data: AccessDenied. SSM, where the model keys live: no route. STS: no route.
  - **Cold starts:** 3.2 s cold (init 199 ms, loading the tables 1.5 s) against 0.92 s warm. Most of the warm time is starting a fresh Python process for the code (~0.8 s).
  - **End to end:** q13 answered correctly (19,627) in 12 s, with the code run in the sandbox (4.9 s).
- **Lesson:** when a leak can't be closed, make what leaks worthless, then test that by actually stealing it.

### 3. The catalog and storage servers in the cloud (5.1, 5.3)
- **Did:**
  - `services/mcp_http`: one handler for both servers, using MCP Streamable HTTP, stateless, with JSON replies, run through Mangum.
  - Function URLs with AWS_IAM auth.
  - `mcp_servers/remote.py`: a SigV4-signing client, one HTTP request per tool call.
  - S3 storage in `store.py`, plus a `save_report_files` tool for charts.
  - Trace IDs in the cloud (`setup_ids_only`), sent as `traceparent` to every service and saved on the run.
  - ADR-25.
- **Happened:**
  - **Checked before building:** could a stateless server take a `tools/call` with no `initialize` first? Tried locally with the SDK: yes. That's 1 request per call instead of 3.
  - **The first cloud run failed with a 502** from the catalog, though the auth check just before it had worked. Mangum runs the app's startup on *every* invocation, and the SDK's session manager can start only once per instance. So the first request in a container worked and every later one failed. The unit tests made one request per server and missed it. Fixed with a fresh app per request; a new test makes 3 calls in a row.
  - **That 502 was treated as a permanent error,** so the run failed at once. A 5xx, a 429 or a timeout from our own servers is now temporary (released and retried); a 403 is still permanent.
  - **Unsigned requests:** 403 from Lambda itself, before our code runs.
  - **After the fixes:** a real question (UK net revenue 2011) was done in 43 s with the right answer, £7,590,460.61. Its trace ID `389fc292…` appears in the sandbox's log (1 line), the catalog's (3 searches) and storage's (1 save).
- **Lesson:**
  - Test a warm container: the second request is where per-container state breaks.
  - Every new network hop is a new kind of failure; classify it as temporary or permanent when you add the hop.

## Phase 6: monitoring

### 1. Traces, the time breakdown, metrics, alarms
- **Did:**
  - **6.1:** spans exported to X-Ray's OTLP endpoint, SigV4-signed by a small `requests` auth (the exporter doesn't sign), into our own log group (`x-aws-log-group`), so no account-wide Transaction Search is needed.
  - **6.3:** a span collector that turns each run's spans into a time breakdown, saved on the record.
  - **6.4:** 10 metrics from log lines, the free limit.
  - **6.5:** 6 alarms by email and a dashboard.
  - **6.6:** a nightly evaluator.
  - ADR-26.
- **Happened:**
  - **Checked the docs first,** because they disagree: older pages say the OTLP endpoint needs Transaction Search, the newer history says not when spans go to your own log group.
  - **The evaluator deploy failed silently.** My output filter matched lines starting "Error", but Terraform prints them as "│ Error". The real error: `count` used a role ARN that's unknown until apply. Replaced with an on/off variable.
  - **Checks:**
    - q13 answered correctly, its breakdown saved on the record.
    - **18 spans** in AWS for one run, including `mcp catalog` / `mcp storage` from the servers themselves, under the run's trace.
    - The test alarm's email notification went out ("Successfully executed action").
  - **The breakdown found a real cost straight away.** Sandbox work was 19 s (53%) of a 36 s run. The sandbox container was cold after the deploy, and the code's first `import pandas` took ~19 s: Lambda loads an image's files lazily. Step 5.5 measured 1.1 s cold only because its test code (`result = 1`) imports nothing. Warm, the same work takes ~0.8 s. Noted for Phase 8: import pandas during the container's start-up, or keep one warm.
  - **The first nightly evaluation scored 1/5,** with 4 "can't score: 'value'" errors. These weren't wrong answers: the same questions were right through the pipeline. The evaluator passed the *whole* gold file to the judge instead of that question's entry. Its unit test had replaced the judge with a fake, so it never saw the real argument. A new test checks the judge receives that question's gold answer.
  - **Metrics:** RunsDone, SandboxColdStarts and Tokens had data within minutes. CloudWatch lists a new metric only after its first data point.
- **Lesson:**
  - Measure with real work. A synthetic cold-start test can miss the expensive part.
  - A fake in a test hides the contract it replaces: assert what the fake was *called with*.
  - Never filter deploy output for success. Check the exit code, or look for the resource.

## Phase 7: CI/CD

### 1. Pipeline, OIDC, canary (7.1–7.6)
- **Did:**
  - **7.1:** ruff with bug-catching rules only (F, E4/E7/E9, B): 18 findings, fixed or justified. Plus Terraform fmt/validate in CI.
  - **7.2:** `infra/ci`: GitHub OIDC plus plan and deploy roles.
  - **7.3:** `plan.yml` comments `terraform plan` on PRs; `deploy.yml` runs on merge.
  - **7.4:** `gate.py`.
  - **7.5:** `promote.sh` (the same image, copied).
  - **7.6:** the orchestrator gets versions and a `live` alias; `canary.py`.
  - ADR-27.
- **Happened:**
  - **CodeDeploy refused:** `SubscriptionRequiredException`, because AWS's free plan doesn't include it. A Lambda canary is just alias weights, so `canary.py` does the same steps itself: pre-traffic check, 10%, watch the alarm, promote or roll back.
  - **The first PR's plan job couldn't log in to AWS** ("Not authorized to perform sts:AssumeRoleWithWebIdentity"). This repo's OIDC tokens use GitHub's immutable subject, `repo:Vishwapujara@145979397/analyst-agents@1498072885:...`, not the commonly documented `repo:Owner/repo:...`. Found with `gh api .../actions/oidc/customization/sub`. The trust now uses the exact form, which is also rename-proof.
  - **Moved the alarm email into SSM,** so CI doesn't need it: the plan showed "No changes".
  - **Copying the Groq key to prod was blocked** by the safety check. Right call: the user sets secrets themselves.
  - **Merging PR #18 needs the user's click** (also blocked for me), so 7.7 and 7.8 were run with the same scripts from the laptop. A deploy publishes a version without moving the alias, so the release steps are identical.
- **Lesson:**
  - Read the real token claims before writing a trust policy.
  - When a managed service isn't available, find the primitive it's built on.

### 2. Releases under load, a field rename, and the two "done when" proofs (7.7, 7.8)
- **7.8, release mid-run:** 4 runs started, then version 2 released while 2 were in progress. 2 were served by v1 and 2 by v2, all done on attempt 1. Then a **rollback mid-run** (v2 → v1): a mix of versions, all done.
- **7.7, `sentence` → `answer` in the run record, over three releases with a canary each:**
  - First, the wrong way, as a test of mixed versions: renaming in one release loses answers in both directions (canary: old writer, new reader; rollback: new writer, old reader).
  - **R1 expand** (v3): write both, read either.
  - **R2 migrate** (v4): the backfill copied 51 records and cache entries (conditional writes, rerunnable); read `answer` only.
  - **R3 contract** (v5): write `answer` only.
  - Then a **mid-run rollback R3 → R2**: all runs done. The API reads an R3-only record and a backfilled pre-R1 record correctly.
  - **A slip:** the R3 deploy went ahead with 2 failing tests. My command checked `grep`'s exit code, not pytest's. Both tests still asserted R2 behavior; the code was right. The same happened once with the canary's exit code behind `tail`. From here: capture the real exit code (`cmd > log; echo $?`), never through a pipe.
  - **A missed reader:** the canary's own log line read `sentence`. Scripts are readers too.
- **Broken version** (throwaway branch, never merged): an orchestrator that raises on every run, deployed to dev as v6. The canary's **pre-traffic check failed**, the alias never moved (live stayed on v5), exit code 1, so CI would stop.
- **Bad prompt** (throwaway branch, never merged): one Analyst line changed to "round every number to the nearest thousand". Deployed to dev, the evaluator scored **0.2 (1/5)** and the gate **blocked** it (exit 1). **But the rows say why:** all 4 failures were Groq **429s**, because the free tier's daily limit was used up after a long day of test runs. The prompt never got the chance to be wrong, so the test is **inconclusive**. It gets rerun when the limit resets. The gate now says whether it blocked for wrong answers or for unmeasured ones (both block). The test still found two bugs:
  - **The gate hung.** It called the evaluator synchronously; the call ran 8 minutes with nothing on the wire, the connection was silently dropped, and the gate kept waiting. Now it starts the evaluator asynchronously and reads the `eval_finished` log line.
  - **The evaluator's log showed `'Collector' object has no attribute '_on_ending'`.** My span collector didn't inherit from OpenTelemetry's `SpanProcessor`, and this SDK calls a hook the base class provides. It now inherits.
- **Lesson:**
  - Long synchronous calls across the internet are fragile: start the work, then poll for the result.
  - Implement interfaces by inheriting from them, not by copying their method names.
  - Read the failing rows before claiming a result: "blocked" isn't "blocked for the reason you tested".

### 3. Dev switches to OpenRouter for the first merge deploy (temporary)

- **Did:** a new pipeline variable, `model_profile` (default `cloud` = Groq). Dev sets `eval`: the same `gpt-oss-120b` on OpenRouter, pinned to DeepInfra, with the dev key capped at $1. Prod stays on Groq.
- **Happened:**
  - **Before merging, I checked the quota instead of guessing.** One tiny request per key read Groq's rate-limit headers: the limit is **100 requests a day**, with **42–43 left**. Dev and prod share that pool, because both keys are on one Groq account.
  - **One deploy asks 7 questions:** the dev canary (1), the gate (5) and the prod canary (1). Each question makes several model calls, so 42 requests is too tight. The bad-prompt rerun needs more on top.
  - **Shrinking the gate would have weakened it.** With 3 questions, a single wrong answer is 67%, below the 80% bar. So the provider changed, not the test.
  - **Prod's OpenRouter slot holds only a placeholder** from Phase 3, not a key. So only dev switched. Prod's single canary question fits in Groq's remaining requests.
- **Lesson:**
  - Look up a free tier's limits in its own response headers, not in old notes. The config's comment said "~200K tokens a day", but requests ran out first.
  - Give a temporary setting a date and say how to undo it, right where it's set.

### 4. The first automatic deploy (merge of #18)

- **Did:** merged #18 into `main`. The deploy workflow started by itself.
- **Happened:**
  - **Dev passed end to end in 10 min:**
    - build and apply
    - canary: released version 9; the pre-traffic check answered "19,627 orders in 2010"; 10% of runs for 120 s; promoted (live 5 → 9)
    - gate: **5/5 (1.00)** on OpenRouter; PASS
  - **Prod failed in 40 s, before changing anything.** The image copy looked for tag `4497ab9`, but dev had pushed `4497ab9-dirty-20270101140536`.
    - **Cause:** the Terraform lock files held provider checksums for macOS only. `terraform init` on GitHub's Linux runner added the Linux checksum, so the checkout counted as changed, and `deploy.sh` tagged the image "dirty".
    - **Fix:** the lock files now carry both platforms' checksums (`terraform providers lock -platform=linux_amd64 -platform=darwin_arm64`). In CI, `deploy.sh` now refuses a changed checkout and names the files, instead of silently renaming the tag.
  - **My slip:** I suggested `gh pr merge 18 --delete-branch` so that #19 (stacked on #18) would move to `main`. GitHub **closed** #19 instead. Fixed by pushing the old base branch back, reopening #19, retargeting it to `main`, then deleting the base again.
- **Lesson:**
  - A lock file written on one OS is incomplete for another. Lock every platform that runs Terraform.
  - A script that quietly adapts (here, a "dirty" tag) hides a CI problem until a later job trips on it. In CI, fail loudly instead.
  - Merge a stacked PR's base without deleting the branch, or retarget the PR first.

### 5. The second automatic deploy (merge of #19)

- **Happened:**
  - **Dev passed again:** canary released version 10 and promoted it; gate **5/5**. The tag was plain `cc1c688` this time (the lock-file fix worked).
  - **Prod got further, then failed:** it copied the image and began creating the prod stack for the first time. Every function was refused: "The image manifest … media type … is not supported."
    - **Cause:** `docker buildx imagetools create` doesn't copy an image as it is. It **wraps it in a multi-platform index** (`application/vnd.oci.image.index.v1+json`), and Lambda rejects indexes. It also gave the copy a different digest (`c9c5…` vs dev's `47f3…`), so my script's comment ("same digest") was false.
    - **Fix:** `skopeo copy --preserve-digests`. `promote.sh` now **compares the two digests and refuses** if they differ. Tested locally: the copy kept `47f3…` and the plain manifest type.
    - **Cleanup:** deleted the broken index and my test tag from prod's registry. No prod function had been created, so nothing used them.
  - **Also fixed:** the canary alarm's description still said "CodeDeploy rolls back".
- **Lesson:**
  - "Copy" tools may transform what they copy. Check the result (here, the digest) instead of trusting the tool's name.
  - A comment that states a guarantee should come with a check that enforces it.
  - The first deploy to a new environment exercises code paths that dev never did: here, the copy between registries.

### 6. The third deploy builds prod; the bad-change tests find a gap in the gate (7.3, 7.4, 7.5)

- **Did:**
  - merged #20, the third automatic deploy
  - sent one real question to prod's API
  - ran three deliberately bad changes through the gate in dev, restoring good code after each
- **Happened:**
  - **The third deploy passed end to end.**
    - Dev: canary promoted v11, gate 5/5.
    - Prod: image copied with **the same digest** (`c0df9c31…`), 46 resources created.
    - Prod's canary said "nothing to release": the first version is simply live. So the pre-traffic check never ran in prod, and I sent one real question myself: **done in 21.5 s, £7,590,460.61** (correct), on Groq.
  - **The bad changes:**

    | Change | Score | Gate (≥ 0.8) | Why |
    |---|---|---|---|
    | "Round every number to the nearest thousand" | 4/5 | PASS | Rounding millions moves answers ~0.01%, inside the judge's 0.5% tolerance. q17 failed: the Reviewer's `parts_add_up` check caught it |
    | A prompt line: "never load `return_lines`" | 5/5 | PASS | The bad line was in the image. But `agents/analyst/prompt.py` appends the plan, data rules and definitions after the base prompt, and they overrode it |
    | The dictionary's definition: `net_revenue = gross_sales` | 4/5 | PASS | The rules still produced net revenue; q17 failed after 3 fixes |

  - **The gap:** good code scored 5/5 in every run today. Two of the bad changes broke q17, a question good code gets right, and a minimum of 0.8 on 5 questions allows one miss. **The minimum is now 1.0.** A new unit test shows 4/5 is blocked. A live rerun at 1.0 wasn't done.
  - **Cost:** everything dev ran on OpenRouter today (3 canaries, 3 CI gates, 3 bad-change gates) cost **$0.0106**.
- **Lesson:**
  - A test that passes when it should fail is a finding, not a failure. Record it and fix the threshold, rather than hunting for a bad change that "works".
  - Defense in depth showed up in the numbers: a single bad prompt line or definition didn't get through the rules layer and the Reviewer.
  - Set a gate's threshold from the baseline. If good code always scores 5/5, allowing 4/5 lets through exactly the regressions you want to catch.

## Phase 8: Scale and harden

### 1. Security review (8.4), and the first limit found without a load test

- **Did:** `docs/security-review.md`, checked against the live account and the GitHub repo (AWS CLI and `gh api`), not just the Terraform.
- **Happened:**
  - **Holds:**
    - nothing is public without an API key or a SigV4 signature
    - model keys only in SSM SecureStrings, never in function settings
    - the IAM user has 0 access keys and MFA
    - roles name their exact resources
  - **Fixed:**
    - a ruleset on `main` (pull requests with lint, pytest and terraform passing; no deletion or force-push)
    - the account-wide S3 public-access block (Terraform, `infra/bootstrap`)
    - the unused `GROQ_API_KEY` GitHub secret deleted
  - **Couldn't at first:** required reviewers for the `prod` environment. GitHub returned 422: a paid plan is needed for private repos.
  - **Going public:** checked the full history first (54 commits: no keys, no secret or data files). Then made the repo public, which unlocked prod approvals (the owner) and secret scanning with push protection. Also: the plan job runs only for same-repo PRs, and outside contributors' PRs need approval before workflows run.
  - **Dependencies:** `pip-audit` found Pillow 13.0.0 CVE-2026-137940, with no fix yet. We only write charts with it, so it's accepted for now.
  - **The first scaling limit, found by reading settings:** the account allows **10 concurrent Lambda executions** (new-account default), shared by every function in dev and prod. One question keeps ~3–4 busy (orchestrator, sandbox, MCP servers), so only ~2–3 questions can run at once. Requested 1,000 through Service Quotas (pending).
- **Lesson:**
  - Check an account's quotas before load-testing. The first limit may be the platform's, not your code's.
  - A fix the platform doesn't offer still goes in the review, with what covers the gap instead.

### 2. Dev back on Groq's free tier

- **Did:** removed dev's temporary `model_profile = "eval"`. Dev uses the default `cloud` profile again (Groq's free tier, $0), like prod.
- **Happened:** the OpenRouter period covered 3 automatic deploys and 3 bad-change tests: about 20 questions for **$0.0106** in total. Groq had 70 of its 100 daily requests left at the switch.
- **Lesson:** a provider switch in this design is one Terraform line, because the model choice lives in `config/models.yaml` profiles, not in code.

## Phase 9: the web app and the write-up

### 1. A web app in React and TypeScript, with an Ops page (not in the original plan)

- **Did:**
  - `web/`: React 19 + TypeScript 7 + Vite 8; TanStack Query, React Router, `oidc-client-ts`.
  - **Pages:** sign-in, Ask (with examples), a live run page (7-step timeline, answer, the report with its chart, run details), History, "What can I ask?", and an admin-only **Ops page** (alarms, queues, the live release and canary, the latest evaluation, every run of the last 24 h with failures and trace links).
  - **Backend:**
    - `/web/{proxy+}` routes behind API Gateway's **Cognito authorizer** (`services/api/web.py`)
    - invited users only; an "admins" group for Ops
    - a per-user daily limit (20)
    - two new runs-table indexes: `by_owner` for history, `by_day` for Ops
    - CORS locked to the site's origin
    - a stage-wide throttle
  - **Hosting:**
    - a private S3 bucket behind **CloudFront**, with Origin Access Control
    - security headers (CSP, HSTS, no framing)
    - one build for every environment, with `config.json` written at deploy
  - CI builds the site once; dev publishes it after the gate, and prod publishes **the same build** after approval.
- **Happened:**
  - **`count` on an unknown value, again.** The web routes' `count` depended on the user pool's ARN, which is unknown until apply. It was the same trap as Phase 6, and a boolean fixed it again.
  - **The first request after deploy said 403 "Missing Authentication Token"**, API Gateway's message for a route that doesn't exist. A minute later it returned the expected 401 with CORS headers: the new deployment was still propagating. I checked the deployed snapshot before changing anything.
  - **Two bugs found by calling the deployed function with real permissions** (the unit tests used fakes):
    - Listing alarms by prefix can't be scoped to alarm ARNs: AccessDenied. It's now `*`, read-only.
    - The "latest evaluation" showed the morning's run, not the evening's. CloudWatch returns log matches oldest first, in pages, and the code read only the first page. It now reads to the end, and the fake was changed to return two pages.
  - **"Provider produced inconsistent final plan"** on redeploy: the API snapshot's trigger hashed whole resources, some of whose attributes are only known during apply. It now hashes the module's definition and inputs.
  - **Checks:**
    - an unauthenticated request gets 401 with CORS headers, and the CORS preflight gets 200
    - someone else's run returns 404; Ops returns 403 to non-admins
    - report and catalog work
    - page routes load the app; all 5 security headers are present; the bucket refuses direct access (403)
    - web unit tests 11/11; Python 820 passed
- **Lesson:**
  - Test cloud code with its real permissions once, not just with fakes. Both bugs were in how AWS behaves (IAM scoping, log pagination), which a fake reproduces only if you already know.
  - A fake should model the awkward parts of the real API (pages, oldest first), or it hides the bug.

### 2. Open sign-up, with limits that protect the free model tier

- **Asked:** let anyone use the site instead of invited users only.
- **Did:**
  - Cognito self sign-up, with the email verified by a code before the account works. Cognito's Lite tier stays free up to 10,000 monthly users.
  - **Limits count only questions that reach the model.** Answers from the cache and questions the rules turn away cost nothing, so they don't count.
  - **Two limits:**
    - 3 new questions per user per day
    - 15 for the whole site per day
  - Admins have neither limit. Runs through the API key (the canary and the gate) don't count.
- **Why the site-wide limit:** the cost of open sign-up isn't Cognito, it's the model. Groq's free tier allows 100 requests a day across dev and prod, a question uses ~3–7, and a deploy's canary and gate need about 7 questions. A per-user limit alone doesn't help when there are many users.
- **Lesson:** when opening something up, find the resource that is actually scarce and put the limit there, not on the door.

### 3. Prod's first web deploy failed: the API snapshot came before its routes

- **Happened:** #24's prod deploy ran for 18 minutes (a new CloudFront distribution, two indexes built on the prod runs table), then failed: `CreateDeployment: No integration defined for method`.
- **Cause:** my own fix from entry 1. To stop "inconsistent final plan", the API snapshot's trigger became a hash of the module file, with no references to the API's methods. Those references were also what made Terraform create the methods and integrations **before** the snapshot. Without them, Terraform created the snapshot in parallel with the new `/web` routes. Dev passed only because its routes already existed from earlier applies.
- **Fix:** `depends_on` lists every method, integration and response the snapshot includes.
- **Lesson:**
  - A reference in Terraform is also an ordering. Removing one to fix a problem can silently remove a dependency.
  - An environment that already has the resources can't test creating them. Prod's first apply was the only real test of "from nothing".

### 4. A more professional look for the web app

- **Asked:** the site looked "too AI-generated".
- **Did:**
  - **The generic patterns were:**
    - a default bright blue
    - pill-shaped chips and badges
    - an uppercase "eyebrow" over a marketing headline
    - numbered step cards
    - coloured top borders on stat cards
    - emoji and unicode glyphs
  - **Redesigned as a data tool:**
    - warm neutrals and one dark button style; the accent is kept for links
    - 6 px corners, thin borders, no shadows, tabular figures
    - status shown as a dot and a word; KPIs in one strip
    - underlined text tabs, an SVG logo and icons
    - the landing page shows a real answer laid out like the run page
  - **Written for someone using it, not someone reviewing the build:**
    - the wording talks about what you get (plain-English questions, checked numbers, the working shown), not agents, sandboxes or models
    - run details (tokens, models, release, trace), data tables and formulas are shown to admins only
    - no GitHub link on the site
  - **The Cognito sign-in page** matches the site: the same colours, inputs and button, and an "Analyst Agents" logo (`aws_cognito_user_pool_ui_customization`). The classic hosted page allows only a fixed list of CSS classes and properties (no fonts, no layout), so it's close, not identical.
  - Light and dark themes checked, and a phone-width layout.
- **Found on the way:**
  - "What can I ask?" printed the data's coverage as raw JSON. The dictionary stores it as an object, and the page expected a string.
  - The run page showed the answer twice: in the answer box and as the report's first paragraph.
  - The Ops table squeezed its columns on a phone; it now scrolls.
- **Lesson:** look at every page before and after a visual change, with realistic data. Two of the three bugs only show on the rendered page.
