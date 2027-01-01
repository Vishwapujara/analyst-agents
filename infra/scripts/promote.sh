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
# skopeo copies the manifest as it is. (Jan 1, 2027: `docker buildx imagetools
# create` wrapped it in a multi-platform index, which Lambda rejects, and which
# has a different digest.) The check below holds the script to "same digest".
SRC="${REGISTRY}/analyst-agents-dev:${TAG}"
DST="${REGISTRY}/analyst-agents-${ENV}:${TAG}"
digest() { aws ecr describe-images --repository-name "$1" --image-ids "imageTag=${TAG}" \
  --query 'imageDetails[0].imageDigest' --output text 2>/dev/null || true; }
if [ -z "$(digest "analyst-agents-${ENV}")" ]; then
  aws ecr get-login-password --region "$REGION" | skopeo login --username AWS --password-stdin "$REGISTRY" > /dev/null
  skopeo copy --preserve-digests "docker://${SRC}" "docker://${DST}"
fi
WANT=$(digest analyst-agents-dev); GOT=$(digest "analyst-agents-${ENV}")
if [ "$WANT" != "$GOT" ]; then
  echo "refusing: ${ENV} has ${TAG} as ${GOT}, but dev tested ${WANT}" >&2
  exit 1
fi
echo "   same digest: ${GOT}"

echo "== 3. apply"
echo "image_tag = \"${TAG}\"" > "${DIR}/image_tag.auto.tfvars"
terraform -chdir="$DIR" apply -auto-approve -input=false
