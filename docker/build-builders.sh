#!/bin/bash
set -euo pipefail

ECR_REGISTRY="${ECR_REGISTRY:?Set ECR_REGISTRY}"

for builder in zeus iris ui proto; do
  echo "Building strike-$builder-builder..."
  docker build \
    --secret id=BUF_TOKEN \
    --secret id=BRYNTUM_AUTH_TOKEN \
    --secret id=TIPTAP_PRO_TOKEN \
    -t "$ECR_REGISTRY/strike-$builder-builder:latest" \
    -f "docker/builders/$builder/Dockerfile" \
    "docker/builders/$builder/"
  echo "Pushing strike-$builder-builder..."
  docker push "$ECR_REGISTRY/strike-$builder-builder:latest"
done

echo "All builder images built and pushed."
