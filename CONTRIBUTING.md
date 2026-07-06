# Contributing

Thanks for improving Open Agent Tag.

## Local Setup

```bash
uv sync --all-extras --dev
cp .env.example .env
```

Fill only the credentials needed for the area you are working on.

## Checks

```bash
uv run ruff check .
uv run pytest -m "not e2e and not eval"
```

Live integration tests are intentionally opt-in because they can call Slack, GitHub, Confluence, Figma, Grafana, Jam.dev, Lucid, Anthropic, and database services.

## Pull Requests

- Keep changes focused.
- Add or update tests for behavior changes.
- Do not commit secrets, real workspace IDs, private URLs, customer data, or internal incident data.
- Prefer generic examples under `config/`.

