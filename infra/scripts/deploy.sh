#!/usr/bin/env bash
# Build the image, push it to ECR, and point the functions at it (Phase 4).
# Usage, from the repo root: infra/scripts/deploy.sh dev|prod
#
# The tag is the git commit (plus "-dirty-<time>" with uncommitted changes), so
# every deployed image says exactly which code it runs, and tags are never reused
# (the repository is IMMUTABLE). The tag is written to image_tag.auto.tfvars
# (git-ignored), so a later plain `terraform apply` keeps the same image.
set -euo pipefail
ENV="${1:?usage: infra/scripts/deploy.sh dev|prod}"
DIR="infra/envs/${ENV}"
REGION=us-east-1
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REPO="${ACCOUNT}.dkr.ecr.${REGION}.amazonaws.com/analyst-agents-${ENV}"

TAG=$(git rev-parse --short HEAD)
DIRTY=$(git status --porcelain --untracked-files=no)
if [ -n "$DIRTY" ] && [ -n "${GITHUB_ACTIONS:-}" ]; then
  # CI promotes the image to prod by the commit's tag: a "-dirty" tag there
  # means something in CI changed a tracked file (Jan 1, 2027: terraform init
  # added the Linux checksum to a lock file that had only the Mac one).
  echo "refusing to deploy: CI changed tracked files:" >&2
  echo "$DIRTY" >&2
  exit 1
fi
if [ -n "$DIRTY" ]; then
  TAG="${TAG}-dirty-$(date +%Y%m%d%H%M%S)"
fi
echo "== image tag: ${TAG}"

echo "== 1. the registry (created first: the functions need an image in it)"
terraform -chdir="$DIR" apply -auto-approve -input=false \
  -target=module.pipeline.aws_ecr_repository.this -var "image_tag=${TAG}" > /dev/null

echo "== 2. build (arm64) and push"
uv export --no-dev --no-hashes --format requirements-txt --no-emit-project -q > requirements.lock.txt
docker buildx build --platform linux/arm64 --provenance=false -f services/Dockerfile \
  --build-arg "RELEASE=${TAG}" -t "${REPO}:${TAG}" --load . > /dev/null
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "${REPO%%/*}" > /dev/null
docker push -q "${REPO}:${TAG}"

echo "== 3. apply"
echo "image_tag = \"${TAG}\"" > "${DIR}/image_tag.auto.tfvars"
terraform -chdir="$DIR" apply -auto-approve -input=false
