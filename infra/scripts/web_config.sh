#!/usr/bin/env bash
# The web app's config.json for an environment, from Terraform's outputs (Phase 9).
# Usage, from the repo root:
#   infra/scripts/web_config.sh dev            what deploy_web.sh publishes
#   infra/scripts/web_config.sh dev --local    for `npm run dev` on a laptop: the API through
#                                              Vite's proxy (see web/vite.config.ts)
#     > web/public/config.json
set -euo pipefail
ENV="${1:?usage: infra/scripts/web_config.sh dev|prod [--local]}"
LOCAL="${2:-}"
OUT=$(terraform -chdir="infra/envs/${ENV}" output -json web)
python3 - "$OUT" "$ENV" "$LOCAL" <<'PY'
import json, sys
o, env, local = json.loads(sys.argv[1]), sys.argv[2], sys.argv[3] == "--local"
print(json.dumps({
    "env": env,
    "region": o["user_pool_id"].split("_")[0],
    "apiBaseUrl": "/api" if local else o["api_base_url"],
    "userPoolId": o["user_pool_id"],
    "clientId": o["client_id"],
    "authDomain": o["auth_domain"],
}, indent=2))
if local:
    print(f"run: API_PROXY={o['api_base_url']} npm run dev", file=sys.stderr)
PY
