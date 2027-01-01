#!/usr/bin/env bash
# Publish the web app (web/) to an environment (Phase 9).
# Usage, from the repo root, after `npm run build` in web/:  infra/scripts/deploy_web.sh dev|prod [dist dir]
#
# The same build goes to every environment (CI builds it once, in the dev job):
# only config.json differs, written here from Terraform's outputs.
# Caching: the hashed files under assets/ never change, so browsers keep them for a
# year; index.html and config.json are revalidated on every visit, so a new release
# shows up at once. CloudFront's copies of those two are invalidated.
set -euo pipefail
ENV="${1:?usage: infra/scripts/deploy_web.sh dev|prod [dist dir]}"
DIST="${2:-web/dist}"
[ -f "${DIST}/index.html" ] || { echo "no build in ${DIST}: run npm run build in web/ first" >&2; exit 1; }

OUT=$(terraform -chdir="infra/envs/${ENV}" output -json web)
field() { python3 -c "import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])" "$OUT" "$1"; }
BUCKET=$(field bucket); DIST_ID=$(field distribution_id); URL=$(field url)
CONFIG=$(mktemp)
bash infra/scripts/web_config.sh "$ENV" > "$CONFIG"

echo "== 1. files to s3://${BUCKET}"
aws s3 sync "$DIST" "s3://${BUCKET}" --delete --only-show-errors \
  --exclude index.html --exclude config.json --cache-control "public,max-age=31536000,immutable"
aws s3 cp "${DIST}/index.html" "s3://${BUCKET}/index.html" --only-show-errors --cache-control "no-cache"
aws s3 cp "$CONFIG" "s3://${BUCKET}/config.json" --only-show-errors --cache-control "no-cache" \
  --content-type application/json
rm -f "$CONFIG"

echo "== 2. CloudFront: refresh index.html and config.json"
aws cloudfront create-invalidation --distribution-id "$DIST_ID" --paths /index.html /config.json \
  --query 'Invalidation.Id' --output text

echo "== 3. check: ${URL}"
for path in "" config.json; do
  code=$(curl -s -o /dev/null -w "%{http_code}" "${URL}${path}")
  echo "   /${path}: ${code}"
  [ "$code" = "200" ] || { echo "the site didn't answer 200" >&2; exit 1; }
done
