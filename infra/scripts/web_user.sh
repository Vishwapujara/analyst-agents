#!/usr/bin/env bash
# Invite someone to the web app (Phase 9): Cognito emails them a temporary password.
# Usage, from the repo root: infra/scripts/web_user.sh dev|prod <email> [--admin]
#   --admin   also add them to "admins", who see the Ops page
# Invited users only: nobody can sign up on their own (infra/modules/auth).
set -euo pipefail
ENV="${1:?usage: infra/scripts/web_user.sh dev|prod <email> [--admin]}"
EMAIL="${2:?an email address}"
POOL=$(terraform -chdir="infra/envs/${ENV}" output -json web | python3 -c "import json,sys; print(json.load(sys.stdin)['user_pool_id'])")

aws cognito-idp admin-create-user --user-pool-id "$POOL" --username "$EMAIL" \
  --user-attributes Name=email,Value="$EMAIL" Name=email_verified,Value=true \
  --desired-delivery-mediums EMAIL --query 'User.UserStatus' --output text
if [ "${3:-}" = "--admin" ]; then
  aws cognito-idp admin-add-user-to-group --user-pool-id "$POOL" --username "$EMAIL" --group-name admins
  echo "added to admins"
fi
echo "invited: a temporary password is on its way by email (valid 7 days)"
