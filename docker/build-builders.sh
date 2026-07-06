#!/bin/bash
set -euo pipefail

REGISTRY="${REGISTRY:?Set REGISTRY}"

for builder in java node protobuf python; do
  image="$REGISTRY/open-agent-tag-$builder-builder:latest"
  echo "Building $image..."
  docker build \
    --secret id=BUF_TOKEN \
    --secret id=BRYNTUM_AUTH_TOKEN \
    --secret id=TIPTAP_PRO_TOKEN \
    -t "$image" \
    -f "docker/builders/$builder/Dockerfile" \
    "docker/builders/$builder/"
  echo "Pushing $image..."
  docker push "$image"
done

echo "All builder images built and pushed."
