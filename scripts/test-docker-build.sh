#!/usr/bin/env bash
# Build the Open Agent Tag Docker image and validate bundled toolchains.

set -euo pipefail

IMAGE="open-agent-tag:test"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NETWORK="open-agent-tag-dind-test"
DIND_CONTAINER="open-agent-tag-dind-test"

SKIP_BUILD=false
BUILD_ONLY=false

for arg in "$@"; do
  [[ "$arg" == "--skip-build" ]] && SKIP_BUILD=true
  [[ "$arg" == "--build-only" ]] && BUILD_ONLY=true
done

cleanup() {
  docker rm -f "$DIND_CONTAINER" 2>/dev/null || true
  docker network rm "$NETWORK" 2>/dev/null || true
}
trap cleanup EXIT

if [[ "$SKIP_BUILD" == false ]]; then
  docker build \
    --secret id=BUF_TOKEN,env=BUF_TOKEN \
    --secret id=BUF_USERNAME,env=BUF_USERNAME \
    --platform linux/arm64 \
    -t "$IMAGE" \
    "$REPO_ROOT"
fi

[[ "$BUILD_ONLY" == true ]] && exit 0

for cmd in \
  "uv --version" \
  "buf --version" \
  "mvn --version" \
  "java -version" \
  "python --version" \
  "poetry --version" \
  "node --version && pnpm --version" \
  "turbo --version" \
  "docker --version" \
  "gh --version"; do
  docker run --rm --platform linux/arm64 "$IMAGE" sh -c "$cmd"
done

docker network create "$NETWORK" 2>/dev/null || true
docker run -d \
  --name "$DIND_CONTAINER" \
  --network "$NETWORK" \
  --privileged \
  -e DOCKER_TLS_CERTDIR="" \
  docker:dind \
  --storage-driver=overlay2 \
  --host=tcp://0.0.0.0:2375 \
  --tls=false

for _ in $(seq 1 20); do
  docker exec "$DIND_CONTAINER" docker info &>/dev/null && break
  sleep 3
done

docker run --rm \
  --platform linux/arm64 \
  --network "$NETWORK" \
  -e "DOCKER_HOST=tcp://$DIND_CONTAINER:2375" \
  "$IMAGE" docker version
