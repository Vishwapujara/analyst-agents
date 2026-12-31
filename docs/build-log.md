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

### Still to do by hand
- **Set the real OpenRouter key** in each environment's SSM parameter. Use a separate key per environment, each with its own spending limit. The parameter currently holds a placeholder.
