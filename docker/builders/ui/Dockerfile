# UI Monorepo builder — Node 20 + pnpm + TypeScript
FROM node:20-slim

ARG PNPM_VERSION=10.17.1

RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# Install pnpm
RUN npm install -g "pnpm@${PNPM_VERSION}"

# Install TypeScript globally (provides tsserver LSP)
RUN npm install -g typescript

# Configure .npmrc with private registry tokens
RUN --mount=type=secret,id=BUF_TOKEN \
    --mount=type=secret,id=BRYNTUM_AUTH_TOKEN \
    --mount=type=secret,id=TIPTAP_PRO_TOKEN \
    BUF_TOKEN=$(cat /run/secrets/BUF_TOKEN) && \
    BRYNTUM_AUTH_TOKEN=$(cat /run/secrets/BRYNTUM_AUTH_TOKEN) && \
    TIPTAP_PRO_TOKEN=$(cat /run/secrets/TIPTAP_PRO_TOKEN) && \
    cat > /root/.npmrc <<EOF
//buf.build/gen/npm/v1/:_authToken=${BUF_TOKEN}
@buf:registry=https://buf.build/gen/npm/v1/
//npm.bryntum.com/:_authToken=${BRYNTUM_AUTH_TOKEN}
@bryntum:registry=https://npm.bryntum.com
//registry.tiptap.dev/:_authToken=${TIPTAP_PRO_TOKEN}
@tiptap-pro:registry=https://registry.tiptap.dev
EOF

WORKDIR /work
