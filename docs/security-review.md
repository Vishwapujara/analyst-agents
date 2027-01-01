# Security review (Phase 8, step 8.4)

Checked on **Jan 1, 2027**, against the live AWS account (us-east-1) and the GitHub repo, not just the Terraform code. Each row says **how** it was checked. The sandbox isolation tests were run in Phase 5 (`infra/scripts/sandbox_checks.py`); they are summarized here, not rerun.

## What holds

| Area | Check | Result |
|---|---|---|
| **Public access: S3** | `get-public-access-block`, `get-bucket-policy-status` on all 5 buckets | All 4 block settings on for every bucket; none public; all encrypted (SSE-S3) |
| **Public access: API** | `get-resources --embed methods` | `POST /runs` and `GET /runs/{id}` require an API key; usage plan: 2 requests/s, burst 5, 200 a day |
| **Public access: MCP servers** | `list-function-url-configs` | Both function URLs use `AWS_IAM` auth. An unsigned request gets 403 (Phase 5) |
| **Public access: Lambda policies** | `get-policy` on every function | Only service principals (API Gateway, EventBridge), each with a source condition. No `*` principal |
| **Secrets: model keys** | `describe-parameters`; env var names of every function | Keys are SSM `SecureString`s, read at start-up. **No function has a key in its environment.** Never in Terraform state, tfvars or `.env` for cloud |
| **Secrets: CI** | workflow files; `gh secret list` | CI holds no model keys. The accuracy gate runs inside AWS. AWS access is by OIDC: no stored AWS keys |
| **Secrets: humans** | `list-access-keys`, `list-mfa-devices`, account summary | The IAM user has **0 access keys** (short-lived `aws login` only) and MFA; root has MFA |
| **Sandbox** | Phase 5 probes, with the sandbox's own stolen credentials | No internet (by name or IP). Reads the data bucket only; writes to reports or data are denied; SSM and STS are unreachable (no route). 60 s / 1024 MB caps |
| **Roles** | every inline policy of every `analyst-agents-*` role, filtered for `*` actions or resources | Resources are named per role. The only `*` resources are actions AWS doesn't scope: `xray:PutTraceSegments`, and the network-interface actions a VPC function needs |
| **CI roles** | trust policies (Phase 7) | `plan` is trusted for pull requests only and can't read API keys. `deploy` is trusted only for the `dev`/`prod` environments, which deploy from `main` only |
| **Encryption at rest** | SQS, DynamoDB, ECR | SQS: SSE on. DynamoDB: AWS-owned key (always on). ECR: AES-256, tags IMMUTABLE, scan on push |
| **Logs** | `describe-log-groups` | Every group has 14-day retention (no unbounded storage of run data) |
| **Dependencies** | `pip-audit` on the 66 runtime packages | 1 known issue; see the table below |

## Findings

Summary: 5 fixed, 5 accepted with reasons, 1 not a problem.

**Going public (Jan 1, 2027).** Before the switch, the full history (54 commits) was checked: no keys, no `.env`, tfvars, state or data files. Visible by choice: the owner's email on commit authors, and the AWS account ID (every endpoint still needs an API key or a SigV4 signature). Added with the switch: the plan workflow runs only for pull requests from this repo's own branches, never forks (it logs in to AWS read-only), and workflows from outside contributors' pull requests need the owner's approval.

| # | Finding | Risk | Decision |
|---|---|---|---|
| 1 | **`main` has no branch protection.** Anyone who can push can push to `main`, which deploys to dev and then prod without a review. | Medium | **Fixed** (Jan 1): ruleset "main: pull requests with passing checks": changes only by pull request; lint, pytest and terraform must pass; no deletion or force-push. 0 approvals required: GitHub doesn't let an author approve their own PR |
| 2 | **Prod deploys have no human approval.** The `prod` environment allows only `main`, but asks nobody. | Medium | **Fixed** (Jan 1): GitHub first refused (HTTP 422: required reviewers on a private repo need a paid plan). After the repo was made public, the owner is the required reviewer on `prod`: every prod deploy waits for one click, after dev's canary and gate |
| 3 | **The deploy role has `PowerUserAccess`.** It's broad, but it can't touch IAM beyond `analyst-agents-{dev,prod}-*` roles, can't change the CI roles, and can't delete the state bucket. | Accepted | Kept. A fine-grained policy for every service Terraform manages would be long and brittle. Only a `main`-branch workflow can assume it, and `main` now changes only through pull requests with passing checks (finding 1) |
| 4 | **No account-level S3 public access block.** Each bucket blocks public access, but a new bucket wouldn't by default. | Low | **Fixed** (Jan 1): `aws_s3_account_public_access_block` in `infra/bootstrap`; verified all 4 settings on |
| 5 | **Pillow 13.0.0: CVE-2026-137940,** no fixed version yet. | Low | Accepted for now. Pillow only *writes* charts; no user image is ever opened. Recheck when a fix ships |
| 6 | **No CloudTrail trail.** Only the 90-day event history. | Low | Accepted: a trail's storage costs money, and 90 days covers this project |
| 7 | **Dev's runs table has no point-in-time recovery** (prod's has). | Low | Accepted: dev data is disposable |
| 8 | **The state bucket has no policy** requiring TLS. | Low | Accepted: the AWS SDKs and Terraform use TLS anyway, and the bucket isn't public |
| 9 | **A leftover GitHub secret `GROQ_API_KEY`**, probably empty, and unused. | Low | **Fixed** (Jan 1): deleted; no workflow referenced it. The repo holds 0 secrets |
| 10 | **Prod's OpenRouter slot holds a placeholder.** | None | Fine: prod uses Groq; a provider without a real key just can't be used |
| 11 | **No GitHub secret scanning** while the repo was private. | Low | **Fixed** (Jan 1): with the repo public, secret scanning and push protection are on (a push containing a recognized key is rejected) |
