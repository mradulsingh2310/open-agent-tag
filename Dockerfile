# ── Stage 1: Python build dependencies ───────────────────────────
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

# ── Stage 2: Buf CLI binary ─────────────────────────────────────
FROM bufbuild/buf:latest AS buf

# ── Stage 3: Fat runtime with all language runtimes ──────────────
FROM python:3.13-slim AS runtime

# Core utilities
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl git gosu gnupg ca-certificates xz-utils \
    && rm -rf /var/lib/apt/lists/*

# ── GitHub CLI (gh) ──────────────────────────────────────────────
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
        | gpg --dearmor -o /usr/share/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
        > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/*

# ── Eclipse Temurin JDK 21 (supports ARM64) ──────────────────────
RUN curl -fsSL https://packages.adoptium.net/artifactory/api/gpg/key/public \
        | gpg --dearmor -o /usr/share/keyrings/adoptium.gpg \
    && echo "deb [signed-by=/usr/share/keyrings/adoptium.gpg] https://packages.adoptium.net/artifactory/deb $(. /etc/os-release && echo $VERSION_CODENAME) main" \
        > /etc/apt/sources.list.d/adoptium.list \
    && apt-get update && apt-get install -y --no-install-recommends temurin-21-jdk \
    && rm -rf /var/lib/apt/lists/*

# ── Maven 3.9.14 ────────────────────────────────────────────────
ARG MAVEN_VERSION=3.9.14
RUN curl -fsSL "https://archive.apache.org/dist/maven/maven-3/${MAVEN_VERSION}/binaries/apache-maven-${MAVEN_VERSION}-bin.tar.gz" \
        | tar -xz -C /opt \
    && ln -s "/opt/apache-maven-${MAVEN_VERSION}/bin/mvn" /usr/local/bin/mvn

# ── Poetry 1.8.5 + ty (Python LSP) ──────────────────────────────
ARG POETRY_VERSION=1.8.5
RUN pip install --no-cache-dir "poetry==${POETRY_VERSION}" ty

# ── Buf CLI (from stage 2) ───────────────────────────────────────
COPY --from=buf /usr/local/bin/buf /usr/local/bin/buf

# ── uv (Python package manager, from builder) ──────────────────
COPY --from=builder /usr/local/bin/uv /usr/local/bin/uv

# ── Eclipse jdtls (Java LSP) ────────────────────────────────────
RUN mkdir -p /opt/jdtls && \
    curl -fsSL "https://download.eclipse.org/jdtls/milestones/1.54.0/jdt-language-server-1.54.0-202511261751.tar.gz" \
        | tar -xz -C /opt/jdtls

# ── Git config ───────────────────────────────────────────────────
# Defense-in-depth for the bot identity model.
#
# All real commits from Strike go through commit_files_via_api() in
# strike/services/github/git_api.py, which posts to GitHub's Git Data
# API with an installation token. Those commits are signed by GitHub
# itself and authored as the strike-bot[bot] identity — they never
# touch this local git config.
#
# However, if ANYTHING ever bypasses that path and runs a plain
# `git commit` inside the container (a stray hook, a forgotten test
# fixture, an agent that slipped past the Bash guard), we want it to
# FAIL LOUDLY rather than silently produce a wrong-identity commit.
#
# To make that happen we:
#   1. Set user.email/user.name to an obviously-fake bot identity, so
#      that even if a leak does land, it's never attributed to a real
#      human contributor.
#   2. Enable commit.gpgsign with a non-existent signing key, so any
#      local `git commit` aborts with:
#        "gpg: signing failed: No secret key"
#      The error is impossible to miss in CI logs.
#
# If you ever see "DOES_NOT_EXIST" in a stack trace, it means a code
# path is doing local git commits when it should be using the
# git_commit MCP tool — fix the call site, not this config.
RUN git config --global commit.gpgsign true && \
    git config --global user.signingkey "DOES_NOT_EXIST" && \
    git config --global user.email "strike-bot@invalid.local" && \
    git config --global user.name "strike-bot (use git_commit MCP tool)"

# ── Build-time secrets → config files ────────────────────────────
# Maven settings.xml (Buf + Confluent repos)
RUN --mount=type=secret,id=BUF_TOKEN \
    BUF_TOKEN=$(cat /run/secrets/BUF_TOKEN) && \
    [ -n "$BUF_TOKEN" ] || { echo "ERROR: BUF_TOKEN secret is empty"; exit 1; } && \
    mkdir -p /root/.m2 && \
    cat > /root/.m2/settings.xml <<EOF
<settings>
  <servers>
    <server>
      <id>buf</id>
      <configuration>
        <httpHeaders>
          <property>
            <name>Authorization</name>
            <value>Bearer ${BUF_TOKEN}</value>
          </property>
        </httpHeaders>
      </configuration>
    </server>
  </servers>
  <profiles>
    <profile>
      <id>default</id>
      <repositories>
        <repository>
          <id>buf</id>
          <url>https://buf.build/gen/maven</url>
          <releases><enabled>true</enabled></releases>
          <snapshots><enabled>false</enabled></snapshots>
        </repository>
        <repository>
          <id>confluent</id>
          <url>https://packages.confluent.io/maven/</url>
        </repository>
      </repositories>
      <pluginRepositories>
        <pluginRepository>
          <id>buf</id>
          <url>https://buf.build/gen/maven</url>
        </pluginRepository>
      </pluginRepositories>
    </profile>
  </profiles>
  <activeProfiles>
    <activeProfile>default</activeProfile>
  </activeProfiles>
</settings>
EOF

# .netrc (Buf CLI auth)
RUN --mount=type=secret,id=BUF_USERNAME \
    --mount=type=secret,id=BUF_TOKEN \
    BUF_TOKEN=$(cat /run/secrets/BUF_TOKEN) && \
    BUF_USERNAME=$(cat /run/secrets/BUF_USERNAME) && \
    [ -n "$BUF_TOKEN" ] || { echo "ERROR: BUF_TOKEN secret is empty"; exit 1; } && \
    [ -n "$BUF_USERNAME" ] || { echo "ERROR: BUF_USERNAME secret is empty"; exit 1; } && \
    printf 'machine buf.build\n    login %s\n    password %s\n' "$BUF_USERNAME" "$BUF_TOKEN" > /root/.netrc && \
    chmod 600 /root/.netrc

# ── .npmrc setup script (runtime) ────────────────────────────────
RUN cat > /usr/local/bin/setup-npmrc <<'SCRIPT'
#!/bin/bash
# Generate .npmrc from environment variables for private registry auth
if [ -n "$BUF_TEAM_NPM_TOKEN" ]; then
    cat > /root/.npmrc <<EOF
@bufteam:registry=https://dealmeridian.buf.dev/gen/npm/v1/
//dealmeridian.buf.dev/gen/npm/v1/:_authToken=${BUF_TEAM_NPM_TOKEN}
@bryntum:registry=https://npm.bryntum.com
//npm.bryntum.com/:_authToken=${BRYNTUM_NPM_TOKEN}
@buf:registry=https://buf.build/gen/npm/v1/
//buf.build/gen/npm/v1/:_authToken=${BUF_BUILD_NPM_TOKEN}
@tiptap-pro:registry=https://registry.tiptap.dev/
//registry.tiptap.dev/:_authToken=${TIPTAP_NPM_TOKEN}
EOF
    echo ".npmrc generated for private registries"
else
    echo "WARN: BUF_TEAM_NPM_TOKEN not set, private npm registries may fail"
fi
SCRIPT
RUN chmod +x /usr/local/bin/setup-npmrc

# ── Application user ─────────────────────────────────────────────
RUN useradd -m -s /bin/bash strike

WORKDIR /app

COPY --from=builder /app/.venv .venv/
COPY --from=builder /app/strike strike/
COPY --from=builder /app/config config/

# ── Wrapper scripts (only pytest needs one) ──────────────────────
COPY docker/scripts/pytest /usr/local/bin/pytest
RUN chmod +x /usr/local/bin/pytest

# ── Node.js 22 + pnpm ─────────────────────────────────────────────
ARG NODE_VERSION=22.14.0
RUN curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-$(dpkg --print-architecture).tar.xz" \
        | tar -xJf - -C /usr/local --strip-components=1 \
    && corepack enable \
    && corepack prepare pnpm@10.17.1 --activate

# ── TypeScript Language Server ────────────────────────────────────
RUN npm install -g typescript-language-server@5.1.0 typescript@5.7.3

# ── ESLint + Prettier (global for LSP support) ─────────────────────
RUN npm install -g eslint@9.39.1 prettier@3.5.2 @eslint/js@9.39.1 typescript-eslint@8.48.0

# ── Turbo (monorepo build system for UI repo) ─────────────────────
RUN npm install -g turbo

# ── Docker CLI (for DinD sidecar, TestContainers) ─────────────────
RUN curl -fsSL https://download.docker.com/linux/debian/gpg | gpg --dearmor -o /usr/share/keyrings/docker.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/docker.gpg] https://download.docker.com/linux/debian $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
        > /etc/apt/sources.list.d/docker.list \
    && apt-get update && apt-get install -y --no-install-recommends docker-ce-cli \
    && rm -rf /var/lib/apt/lists/*

# ── LSP plugin directories ──────────────────────────────────────
RUN mkdir -p /app/plugins/ty /app/plugins/jdtls /app/plugins/typescript

# ty (Python LSP — Rust binary, no Node.js needed)
RUN echo '{"name":"ty-lsp","version":"0.1.0"}' > /app/plugins/ty/plugin.json \
    && echo '{"python":{"command":"ty","args":["server"],"extensionToLanguage":{".py":"python"}}}' > /app/plugins/ty/.lsp.json

# jdtls (Java) plugin
RUN echo '{"name":"jdtls-lsp","version":"0.1.0"}' > /app/plugins/jdtls/plugin.json \
    && echo '{"java":{"command":"java","args":["-Declipse.application=org.eclipse.jdt.ls.core.id1","-Dosgi.bundles.defaultStartLevel=4","-Declipse.product=org.eclipse.jdt.ls.core.product","-Dlog.level=ALL","-jar","/opt/jdtls/plugins/org.eclipse.equinox.launcher_1.6.900.v20240613-2009.jar","-configuration","/opt/jdtls/config_linux","--add-modules=ALL-SYSTEM","--add-opens","java.base/java.util=ALL-UNNAMED","--add-opens","java.base/java.lang=ALL-UNNAMED"],"extensionToLanguage":{".java":"java"}}}' > /app/plugins/jdtls/.lsp.json

# TypeScript LSP plugin
RUN echo '{"name":"typescript-lsp","version":"5.1.0"}' > /app/plugins/typescript/plugin.json \
    && echo '{"typescript":{"command":"typescript-language-server","args":["--stdio"],"extensionToLanguage":{".ts":"typescript",".tsx":"typescript",".js":"javascript",".jsx":"javascript",".mjs":"javascript",".cjs":"javascript",".mts":"typescript",".cts":"typescript"}}}' > /app/plugins/typescript/.lsp.json

RUN chown -R strike:strike /app

# Set PATH for Python venv and Node.js global packages
ENV PATH="/app/.venv/bin:/usr/local/bin:$PATH"
ENV NODE_PATH="/usr/local/lib/node_modules"
ENV ENABLE_LSP_TOOL=1

EXPOSE 8080

# Generate .npmrc at startup, copy to strike user, fix ownership, then drop to strike user
CMD ["sh", "-c", "setup-npmrc; \
    mkdir -p /home/strike && cp /root/.npmrc /home/strike/.npmrc 2>/dev/null || true; \
    chown -R strike:strike /app/data /app/repos /home/strike 2>/dev/null; \
    exec gosu strike python -m strike.main"]
