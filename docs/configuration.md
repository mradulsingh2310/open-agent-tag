# Configuration

Open Agent Tag loads configuration from `.env`, `config/repos.yaml`, and `config/slack.yaml`.

## Environment

Use `.env.example` as the source of truth for supported environment variables. Start with Slack, Anthropic, GitHub, and PostgreSQL, then add optional integrations as needed.

## Repositories

`config/repos.yaml` describes the repositories the agent can search, review, clone, and modify.

Each repo supports:

- `name`: human-readable name
- `slug`: comma-separated aliases users can type
- `url`: Git remote URL
- `branch`: default branch
- `description`: context included in prompts
- `review.lint_commands`: commands run inside generated worktrees
- `changelog`: release note settings

## Slack Channels

`config/slack.yaml` helps route Slack search. Use generic descriptions and keywords that explain why a channel matters.

