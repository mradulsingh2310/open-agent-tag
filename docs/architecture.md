# Architecture

Open Agent Tag is organized around a small runtime core and integration-specific services.

## Runtime

- `src/open_agent_tag/main.py` boots config, repositories, service clients, the MCP tool server, Slack handlers, and the REST API.
- `src/open_agent_tag/agents/` defines specialized Claude SDK agents and the shared runner/session layer.
- `src/open_agent_tag/tools/` exposes a compact MCP interface. `call_tool` routes to a typed dispatcher instead of registering a large schema per tool.

## Interfaces

- Slack enters through `handlers/`.
- Web and desktop clients enter through `api/`.
- GitHub webhooks enter through `infra/webhook_handlers.py`.
- Persistent state flows through `db/` repositories and SQLAlchemy models.

## Integrations

Integration clients live under `services/`. The dispatcher keeps agent tools independent from provider-specific implementation details.

