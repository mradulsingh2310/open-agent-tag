# ── Stage 1: build dependencies ──────────────────────────────────
FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project

COPY strike/ strike/
COPY config/ config/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen

# ── Stage 2: slim runtime ───────────────────────────────────────
FROM python:3.13-slim

# curl is needed for ECS health checks; gosu for dropping root after fixing volume perms
RUN apt-get update && apt-get install -y --no-install-recommends curl git docker.io gosu \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -s /bin/bash strike

WORKDIR /app

COPY --from=builder /app/.venv .venv/
COPY --from=builder /app/strike strike/
COPY --from=builder /app/config config/

# Install wrapper scripts that delegate build commands to builder containers
COPY docker/scripts/ /usr/local/bin/
RUN chmod +x /usr/local/bin/mvn /usr/local/bin/pnpm /usr/local/bin/poetry \
    /usr/local/bin/buf /usr/local/bin/java /usr/local/bin/javac \
    /usr/local/bin/node /usr/local/bin/npx /usr/local/bin/pytest

RUN chown -R strike:strike /app

ENV PATH="/app/.venv/bin:$PATH"
ENV DOCKER_HOST=tcp://localhost:2375

EXPOSE 8080

# Start as root to fix volume ownership, then drop to strike user
CMD chown -R strike:strike /app/data /app/repos 2>/dev/null; exec gosu strike python -m strike.main
