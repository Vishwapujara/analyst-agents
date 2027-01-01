#!/usr/bin/env bash
# Promote the image dev tested to another environment (Phase 7, step 7.5).
# Usage, from the repo root: infra/scripts/promote.sh prod <tag>
#
# The same build, not a rebuild: the image is copied from dev's registry to the
# target's with the same tag (same layers, same digest), so prod runs exactly the
# bytes that passed dev's canary and accuracy gate.
set -euo pipefail
ENV="${1:?usage: infra/scripts/promote.sh prod <tag>}"
TAG="${2:?the image tag dev runs}"
DIR="infra/envs/${ENV}"
REGION=us-east-1
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGISTRY="${ACCOUNT}.dkr.ecr.${REGION}.amazonaws.com"

echo "== 1. the ${ENV} registry"
terraform -chdir="$DIR" apply -auto-approve -input=false \
  -target=module.pipeline.aws_ecr_repository.this -var "image_tag=${TAG}" > /dev/null

echo "== 2. copy ${TAG} from dev to ${ENV}"
aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY" > /dev/null
if ! aws ecr describe-images --repository-name "analyst-agents-${ENV}" --image-ids "imageTag=${TAG}" > /dev/null 2>&1; then
  docker buildx imagetools create --tag "${REGISTRY}/analyst-agents-${ENV}:${TAG}" "${REGISTRY}/analyst-agents-dev:${TAG}"
fi

echo "== 3. apply"
echo "image_tag = \"${TAG}\"" > "${DIR}/image_tag.auto.tfvars"
terraform -chdir="$DIR" apply -auto-approve -input=false
