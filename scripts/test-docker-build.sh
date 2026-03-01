#!/usr/bin/env bash
# Test the Strike Docker image build and validate all repo toolchains.
# Usage:
#   ./scripts/test-docker-build.sh              # build + all repo tests
#   ./scripts/test-docker-build.sh --build-only  # just build the image
#   ./scripts/test-docker-build.sh --skip-build  # skip build, use existing strike:test
#
# Prerequisites:
#   BUF_TOKEN and BUF_USERNAME must be set in your environment.
#   GITHUB_TOKEN must be set (used by setup-npmrc internally, and gh CLI in container).
#   BUF_TEAM_NPM_TOKEN, BRYNTUM_NPM_TOKEN, BUF_BUILD_NPM_TOKEN, TIPTAP_NPM_TOKEN must be set.

set -euo pipefail

IMAGE="strike:test"
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REPOS_DIR="$REPO_ROOT/repos"
NETWORK="strike-dind-test"
DIND_CONTAINER="strike-dind-test"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
pass() { echo -e "${GREEN}✓ $1${NC}"; }
fail() { echo -e "${RED}✗ $1${NC}"; FAILURES+=("$1"); }
info() { echo -e "${BLUE}→ $1${NC}"; }
header() { echo -e "\n${YELLOW}━━━ $1 ━━━${NC}"; }

FAILURES=()
SKIP_BUILD=false
BUILD_ONLY=false

for arg in "$@"; do
  [[ "$arg" == "--skip-build" ]] && SKIP_BUILD=true
  [[ "$arg" == "--build-only" ]] && BUILD_ONLY=true
done

cleanup() {
  info "Cleaning up DinD containers..."
  docker rm -f "$DIND_CONTAINER" 2>/dev/null || true
  docker network rm "$NETWORK" 2>/dev/null || true
}
trap cleanup EXIT

# ── Load .env if vars not already set ────────────────────────────
ENV_FILE="$REPO_ROOT/.env"
if [[ -f "$ENV_FILE" ]]; then
  while IFS= read -r line || [[ -n "$line" ]]; do
    # Skip comments and blank lines
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    [[ -z "${line//[[:space:]]/}" ]] && continue
    # Only process KEY=VALUE lines; don't eval — read key and value separately
    if [[ "$line" =~ ^([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]]; then
      key="${BASH_REMATCH[1]}"
      val="${BASH_REMATCH[2]}"
      # Only set if not already exported in the environment
      if [[ -z "${!key:-}" ]]; then
        export "$key=$val"
      fi
    fi
  done < "$ENV_FILE"
fi

# ── Prereq checks ────────────────────────────────────────────────
header "Checking prerequisites"
for var in BUF_TOKEN BUF_USERNAME BUF_TEAM_NPM_TOKEN BRYNTUM_NPM_TOKEN BUF_BUILD_NPM_TOKEN TIPTAP_NPM_TOKEN; do
  if [[ -z "${!var:-}" ]]; then
    echo -e "${RED}ERROR: $var is not set (not in environment or $ENV_FILE)${NC}"; exit 1
  fi
done
pass "All required env vars present"

# ── Phase 1: Build ───────────────────────────────────────────────
if [[ "$SKIP_BUILD" == false ]]; then
  header "Building Docker image ($IMAGE)"
  docker build \
    --secret id=BUF_TOKEN,env=BUF_TOKEN \
    --secret id=BUF_USERNAME,env=BUF_USERNAME \
    --no-cache-filter=runtime \
    --platform linux/arm64 \
    -t "$IMAGE" \
    "$REPO_ROOT"
  pass "Image built: $IMAGE"
else
  info "Skipping build, using existing $IMAGE"
fi

[[ "$BUILD_ONLY" == true ]] && { pass "Build-only mode, done."; exit 0; }

# ── Phase 2: Verify binaries baked in ───────────────────────────
header "Verifying binaries in image"

run_check() {
  local label="$1"; shift
  if docker run --rm --platform linux/arm64 "$IMAGE" sh -c "$*" &>/dev/null; then
    pass "$label"
  else
    fail "$label"
  fi
}

run_check "uv"            "uv --version"
run_check "buf"           "buf --version"
run_check "mvn"           "mvn --version"
run_check "java"          "java -version"
run_check "python"        "python --version"
run_check "poetry"        "poetry --version"
run_check "node + pnpm"   "node --version && pnpm --version"
run_check "turbo"         "turbo --version"
run_check "docker CLI"    "docker --version"
run_check "gh"            "gh --version"
run_check "settings.xml"  "grep -q 'Bearer' /root/.m2/settings.xml"
run_check ".netrc"        "grep -q 'login' /root/.netrc"

# ── Common docker run args for repo tests ────────────────────────
COMMON_ARGS=(
  --rm
  --platform linux/arm64
  -e "BUF_TEAM_NPM_TOKEN=$BUF_TEAM_NPM_TOKEN"
  -e "BRYNTUM_NPM_TOKEN=$BRYNTUM_NPM_TOKEN"
  -e "BUF_BUILD_NPM_TOKEN=$BUF_BUILD_NPM_TOKEN"
  -e "TIPTAP_NPM_TOKEN=$TIPTAP_NPM_TOKEN"
  -e "DOCKER_HOST=tcp://$DIND_CONTAINER:2375"
)

run_repo_cmd() {
  local label="$1"
  local repo_path="$2"
  local cmd="$3"
  echo -e "${BLUE}┌─ $label${NC}"
  echo -e "${BLUE}│  \$ $cmd${NC}"
  echo -e "${BLUE}│${NC}"
  docker run "${COMMON_ARGS[@]}" \
    -v "$repo_path:/workspace" -w /workspace \
    "$IMAGE" bash -c "$cmd" 2>&1 | sed 's/^/   /'
  local exit_code="${PIPESTATUS[0]}"
  if [[ "$exit_code" -eq 0 ]]; then
    echo -e "${BLUE}└─${NC} ${GREEN}✓ $label${NC}"
  else
    echo -e "${BLUE}└─${NC} ${RED}✗ $label${NC}"
    FAILURES+=("$label")
  fi
}

# ── Phase 3: Start DinD sidecar ─────────────────────────────────
header "Starting DinD sidecar"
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

info "Waiting for DinD daemon to be ready..."
for i in $(seq 1 20); do
  if docker exec "$DIND_CONTAINER" docker info &>/dev/null; then
    pass "DinD daemon ready"
    break
  fi
  [[ $i -eq 20 ]] && { fail "DinD daemon did not start"; }
  sleep 3
done

# Override COMMON_ARGS with network for DinD connectivity
COMMON_ARGS+=(--network "$NETWORK")

# ── Phase 4: Proto ───────────────────────────────────────────────
header "Proto — buf lint + build"
PROTO_DIR="$REPOS_DIR/Proto models"
if [[ -d "$PROTO_DIR" ]]; then
  run_repo_cmd "proto: buf lint"  "$PROTO_DIR" "buf lint"
  run_repo_cmd "proto: buf build" "$PROTO_DIR" "buf build"
else
  echo -e "${YELLOW}⚠ Proto repo not found at '$PROTO_DIR', skipping${NC}"
fi

# ── Phase 5: Zeus ────────────────────────────────────────────────
header "Zeus — compile + unit tests + integration tests"
ZEUS_DIR="$REPOS_DIR/Zeus"
if [[ -d "$ZEUS_DIR" ]]; then
  run_repo_cmd "zeus: mvn clean install" "$ZEUS_DIR" \
    "mvn clean install -DskipTests"
  run_repo_cmd "zeus: unit tests (no IT)" "$ZEUS_DIR" \
    "mvn -B package --file pom.xml"
else
  echo -e "${YELLOW}⚠ Zeus repo not found at '$ZEUS_DIR', skipping${NC}"
fi

# ── Phase 6: Hera ────────────────────────────────────────────────
header "Hera — uv sync + ruff"
HERA_DIR="$REPOS_DIR/Hera"
if [[ -d "$HERA_DIR" ]]; then
  run_repo_cmd "hera: uv sync + ruff" "$HERA_DIR" \
    "uv sync && uv run ruff check ."
else
  echo -e "${YELLOW}⚠ Hera repo not found at '$HERA_DIR', skipping${NC}"
fi

# ── Phase 7: Iris ────────────────────────────────────────────────
header "Iris — poetry install + ruff"
IRIS_DIR="$REPOS_DIR/Iris"
if [[ -d "$IRIS_DIR" ]]; then
  run_repo_cmd "iris: poetry install + ruff" "$IRIS_DIR" \
    "poetry install --with dev && poetry run ruff check ."
else
  echo -e "${YELLOW}⚠ Iris repo not found at '$IRIS_DIR', skipping${NC}"
fi

# ── Phase 8: UI ──────────────────────────────────────────────────
header "UI Monorepo — pnpm install + turbo lint"
UI_DIR="$REPOS_DIR/UI Monorepo"
if [[ -d "$UI_DIR" ]]; then
  run_repo_cmd "ui: pnpm install + turbo lint" "$UI_DIR" \
    "setup-npmrc && pnpm install --frozen-lockfile && turbo lint"
else
  echo -e "${YELLOW}⚠ UI repo not found at '$UI Monorepo', skipping${NC}"
fi

# ── Summary ──────────────────────────────────────────────────────
header "Summary"
if [[ ${#FAILURES[@]} -eq 0 ]]; then
  echo -e "${GREEN}All checks passed.${NC}"
  exit 0
else
  echo -e "${RED}Failed checks:${NC}"
  for f in "${FAILURES[@]}"; do echo -e "  ${RED}✗ $f${NC}"; done
  exit 1
fi
