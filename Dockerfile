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

# curl is needed for ECS health checks
RUN apt-get update && apt-get install -y --no-install-recommends curl git \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -s /bin/bash strike

WORKDIR /app

COPY --from=builder /app/.venv .venv/
COPY --from=builder /app/strike strike/
COPY --from=builder /app/config config/

RUN chown -R strike:strike /app

ENV PATH="/app/.venv/bin:$PATH"

USER strike

EXPOSE 8080

CMD ["python", "-m", "strike.main"]
