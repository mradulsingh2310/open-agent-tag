# Python builder: Python 3.13 + Poetry + ty
FROM python:3.13-slim

ARG POETRY_VERSION=1.8.5

RUN apt-get update && apt-get install -y --no-install-recommends git curl \
    && rm -rf /var/lib/apt/lists/*

# Install Poetry
RUN pip install --no-cache-dir "poetry==${POETRY_VERSION}"

# Install ty (Astral Rust-based Python type checker / LSP)
RUN pip install --no-cache-dir ty

WORKDIR /work
