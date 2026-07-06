# Development

## Install

```bash
uv sync --all-extras --dev
```

## Run

```bash
uv run open-agent-tag
```

## Test

```bash
uv run ruff check .
uv run pytest -m "not e2e and not eval"
```

## Live Tests

Run e2e and eval tests only when the required credentials are present. They can call paid or private services.

