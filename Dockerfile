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
RUN apt-get update && apt-get install -y --no-install-recommends curl git gosu \
    && rm -rf /var/lib/apt/lists/*

RUN git config --global commit.gpgsign false && \
    git config --global user.email "msingh@dealmeridian.com" && \
    git config --global user.name "Mradul Singh"

RUN useradd -m -s /bin/bash strike

WORKDIR /app

COPY --from=builder /app/.venv .venv/
COPY --from=builder /app/strike strike/
COPY --from=builder /app/config config/

# ── LSP servers & plugin directories ──────────────────────────────
# Node.js is needed for pyright and vtsls (install BEFORE wrapper scripts)
RUN apt-get update && apt-get install -y --no-install-recommends nodejs npm \
    && npm install -g pyright@latest @vtsls/language-server@latest \
    && rm -rf /var/lib/apt/lists/*

# Install wrapper scripts that delegate build commands to builder containers
COPY docker/scripts/ /usr/local/bin/
RUN chmod +x /usr/local/bin/builder-common.sh /usr/local/bin/mvn /usr/local/bin/pnpm \
    /usr/local/bin/poetry /usr/local/bin/buf /usr/local/bin/java /usr/local/bin/javac \
    /usr/local/bin/node /usr/local/bin/npx /usr/local/bin/pytest

# Create LSP plugin directories with .lsp.json configs
RUN mkdir -p /app/plugins/pyright /app/plugins/vtsls

# Pyright plugin
RUN echo '{"name":"pyright-lsp","version":"0.1.0"}' > /app/plugins/pyright/plugin.json \
    && echo '{"python":{"command":"pyright-langserver","args":["--stdio"],"extensionToLanguage":{".py":"python"}}}' > /app/plugins/pyright/.lsp.json

# vtsls (TypeScript/JavaScript) plugin
RUN echo '{"name":"vtsls-lsp","version":"0.1.0"}' > /app/plugins/vtsls/plugin.json \
    && echo '{"typescript":{"command":"vtsls","args":["--stdio"],"extensionToLanguage":{".ts":"typescript",".tsx":"typescriptreact",".js":"javascript",".jsx":"javascriptreact"}}}' > /app/plugins/vtsls/.lsp.json

COPY --from=docker:cli /usr/local/bin/docker /usr/local/bin/docker

RUN chown -R strike:strike /app

ENV PATH="/app/.venv/bin:$PATH"
ENV DOCKER_HOST=tcp://localhost:2375
ENV ENABLE_LSP_TOOL=1

EXPOSE 8080

# Start as root to fix volume ownership, then drop to strike user
CMD chown -R strike:strike /app/data /app/repos 2>/dev/null; exec gosu strike python -m strike.main
