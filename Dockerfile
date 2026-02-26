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
FROM python:3.13-slim

# Core utilities
RUN apt-get update && apt-get install -y --no-install-recommends \
        curl git gosu gnupg ca-certificates \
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

# ── Maven 3.9.12 ────────────────────────────────────────────────
ARG MAVEN_VERSION=3.9.12
RUN curl -fsSL "https://dlcdn.apache.org/maven/maven-3/${MAVEN_VERSION}/binaries/apache-maven-${MAVEN_VERSION}-bin.tar.gz" \
        | tar -xz -C /opt \
    && ln -s "/opt/apache-maven-${MAVEN_VERSION}/bin/mvn" /usr/local/bin/mvn

# ── Poetry 1.8.5 + ty (Python LSP) ──────────────────────────────
ARG POETRY_VERSION=1.8.5
RUN pip install --no-cache-dir "poetry==${POETRY_VERSION}" ty

# ── Buf CLI (from stage 2) ───────────────────────────────────────
COPY --from=buf /usr/local/bin/buf /usr/local/bin/buf

# ── Eclipse jdtls (Java LSP) ────────────────────────────────────
RUN mkdir -p /opt/jdtls && \
    curl -fsSL "https://download.eclipse.org/jdtls/milestones/1.54.0/jdt-language-server-1.54.0-202511261751.tar.gz" \
        | tar -xz -C /opt/jdtls

# ── Git config ───────────────────────────────────────────────────
RUN git config --global commit.gpgsign false && \
    git config --global user.email "msingh@dealmeridian.com" && \
    git config --global user.name "Mradul Singh"

# ── Build-time secrets → config files ────────────────────────────
# Maven settings.xml (Buf + Confluent repos)
RUN --mount=type=secret,id=BUF_TOKEN \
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
            <value>Bearer $(cat /run/secrets/BUF_TOKEN)</value>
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
    printf 'machine buf.build\n    login %s\n    password %s\n' "$(cat /run/secrets/BUF_USERNAME)" "$(cat /run/secrets/BUF_TOKEN)" > /root/.netrc && \
    chmod 600 /root/.netrc

# ── Application user ─────────────────────────────────────────────
RUN useradd -m -s /bin/bash strike

WORKDIR /app

COPY --from=builder /app/.venv .venv/
COPY --from=builder /app/strike strike/
COPY --from=builder /app/config config/

# ── Wrapper scripts (only pytest needs one) ──────────────────────
COPY docker/scripts/pytest /usr/local/bin/pytest
RUN chmod +x /usr/local/bin/pytest

# ── LSP plugin directories ──────────────────────────────────────
RUN mkdir -p /app/plugins/ty /app/plugins/jdtls

# ty (Python LSP — Rust binary, no Node.js needed)
RUN echo '{"name":"ty-lsp","version":"0.1.0"}' > /app/plugins/ty/plugin.json \
    && echo '{"python":{"command":"ty","args":["server"],"extensionToLanguage":{".py":"python"}}}' > /app/plugins/ty/.lsp.json

# jdtls (Java) plugin
RUN echo '{"name":"jdtls-lsp","version":"0.1.0"}' > /app/plugins/jdtls/plugin.json \
    && echo '{"java":{"command":"java","args":["-Declipse.application=org.eclipse.jdt.ls.core.id1","-Dosgi.bundles.defaultStartLevel=4","-Declipse.product=org.eclipse.jdt.ls.core.product","-Dlog.level=ALL","-jar","/opt/jdtls/plugins/org.eclipse.equinox.launcher_1.6.900.v20240613-2009.jar","-configuration","/opt/jdtls/config_linux","--add-modules=ALL-SYSTEM","--add-opens","java.base/java.util=ALL-UNNAMED","--add-opens","java.base/java.lang=ALL-UNNAMED"],"extensionToLanguage":{".java":"java"}}}' > /app/plugins/jdtls/.lsp.json

RUN chown -R strike:strike /app

ENV PATH="/app/.venv/bin:$PATH"
ENV ENABLE_LSP_TOOL=1

EXPOSE 8080

# Start as root to fix volume ownership, then drop to strike user
CMD ["sh", "-c", "chown -R strike:strike /app/data /app/repos 2>/dev/null; exec gosu strike python -m strike.main"]
