# Strike

**Strike** is an AI-powered engineering assistant that lives in Slack and answers questions by cross-referencing your team's **code**, **docs**, **designs**, **infrastructure**, and **communications**. It uses Claude (Anthropic) with a tool-calling loop and specialized sub-agents to search GitHub repos, Confluence, Figma, Lucid Charts, Grafana, Slack, and Jam.dev, with a persistent PostgreSQL memory store for user-scoped facts and mappings.

Strike provides a **REST API** for web/desktop integrations with SSE streaming, supports **coding workflows** via git worktrees, and automates **release notes** generation from PRs with Confluence publishing.

## Features

- **Code** — Search and read files from cloned GitHub repositories (grep-style search, read by path/line range, glob listing).
- **Pull Requests** — List open PRs, view diffs, read files from PR branches, filtered by app paths for monorepos.
- **Docs** — Search Confluence (CQL) and read page content (PRDs, RFCs, runbooks), including image attachments.
- **Design** — Browse Figma files/components and read file structure and comments.
- **Architecture Diagrams** — Search and read Lucid Charts documents, get page listings, export diagrams as PNG.
- **Observability** — Query Grafana/Loki logs via LogQL and search dashboards for production debugging.
- **Slack Context** — Search workspace messages (with Slack syntax), read threads with automatic summarization (>10 messages), fetch images and files.
- **Session Memory** — PostgreSQL-backed persistent store per user for facts, corrections, and mappings with full-text search.
- **Bug Investigation** — Automatic Jam.dev recording detection with console logs, network requests, screenshots, user events, and video transcripts.
- **Release Notes** — AI-generated release notes from PRs with monorepo filtering, automatic Confluence publishing, triggered via GitHub webhooks.
- **Coding Workflow** — Create isolated git worktrees, make changes, commit, and create PRs directly from conversations.
- **Plan Mode** — Interactive planning with "Proceed", "Show More", "Feedback", "Cancel" buttons before executing actions.
- **REST API** — Web and desktop integrations via FastAPI with SSE streaming (Vercel AI SDK format).
- **Specialized Agents** — 10+ sub-agents optimized for specific tasks (code exploration, bug investigation, PR analysis, etc.)

## Prerequisites

- **Python 3.11+**
- **PostgreSQL** — For session and memory storage
- **Slack app** with Bot Token and App-Level Token (Socket Mode)
- **Slack User Token** (optional) — For Slack search and context tools
- **Anthropic API key** (Claude)
- **Confluence** base URL and API credentials (email + API token)
- **Figma** access token and team ID
- **GitHub token** (optional but recommended for private repos)
- **NVIDIA NIM API key** (optional) — For embedded proxy supporting non-Anthropic LLM models

## Installation

Clone the repo and install with [uv](https://docs.astral.sh/uv/) (recommended) or pip:

```bash
# With uv
uv sync

# Or with pip
pip install -e .
```

## Configuration

### 1. Environment variables

Copy the example env file and fill in your secrets:

```bash
cp .env.example .env
```

Required variables (see `.env.example` for the full list):

| Variable | Description |
|----------|-------------|
| `SLACK_BOT_TOKEN` | Slack Bot User OAuth Token (`xoxb-...`) |
| `SLACK_APP_TOKEN` | Slack App-Level Token for Socket Mode (`xapp-...`) |
| `ANTHROPIC_API_KEY` | Anthropic API key for Claude |
| `CONFLUENCE_BASE_URL` | e.g. `https://yourcompany.atlassian.net/wiki` |
| `CONFLUENCE_EMAIL` | Email for Confluence API auth |
| `CONFLUENCE_API_TOKEN` | Confluence API token |
| `FIGMA_ACCESS_TOKEN` | Figma personal access token |
| `FIGMA_TEAM_ID` | Figma team ID |
| `COMPANY_NAME` | Your company/team name (used in system prompt) |

Optional:

- `GITHUB_TOKEN` — Private repos, PR tools
- `SLACK_USER_TOKEN` — Slack search, thread reading, context tools
- `NVIDIA_NIM_API_KEY` — Embedded proxy for non-Anthropic models
- `JAM_API_KEY` — Jam.dev bug automation
- `GRAFANA_URL` + `GRAFANA_TOKEN` — Grafana/Loki log queries
- `LUCID_API_KEY` — Lucid Charts diagrams
- `BUG_REPORT_CHANNEL_ID` — Automated bug report channel
- `ALLOWED_CODING_USERGROUP_ID` — Slack usergroup authorized for coding features

### 2. Repos and settings: `config/repos.yaml`

Define repositories, changelog settings, and model configuration:

```yaml
repos:
  - name: MyBackend
    url: https://github.com/your-org/backend.git
    branch: main
    description: "Backend API and business logic."
    changelog:
      enabled: true
      staging_workflow: "promote-staging.yml"
      apps:
        - name: WebApp
          staging_workflow: "web-promote-staging.yaml"
          staging_url: "https://web.staging.example.com/"
          in_depth_testing: true
          paths:
            - "apps/web/**"

settings:
  claude_model: claude-haiku-4-5-20251001
  claude_vision_model: claude-sonnet-4-5-20250929
  max_tool_rounds: 30
  sync_interval_seconds: 900
  stale_threshold_seconds: 300
  changelog_model: claude-sonnet-4-6
  changelog_triage_model: claude-haiku-4-5-20251001
  changelog_max_tool_rounds: 15
  confluence_changelog_parent_id: "229965825"

  # Cost per million tokens (USD) — used for OTel cost metrics
  model_pricing:
    claude-haiku-4-5-20251001:
      input: 1.0
      output: 5.0
    claude-sonnet-4-5-20250929:
      input: 3.0
      output: 15.0
    claude-sonnet-4-6:
      input: 3.0
      output: 15.0
```

### 3. Slack channels: `config/slack.yaml` (optional)

Configure Slack channels for search guidance:

```yaml
channels:
  - id: C0A8GAZSQ79
    name: "#proj-resident-portal"
    description: "Resident portal related channel"
    keywords: [resident, portal]

settings:
  max_search_results: 20
  max_thread_messages: 50
  thread_summary_model: "claude-haiku-4-5-20251001"
  max_image_bytes: 5242880
```

## Running Strike

From the project root:

```bash
# With uv
uv run strike

# Or after pip install -e .
strike
```

Strike will:

1. Load `.env`, `config/repos.yaml`, and `config/slack.yaml`
2. Create `data/`, `repos/`, and `worktrees/` directories
3. Initialize PostgreSQL database for sessions and memory
4. Clone or update repos into `repos/`
5. Verify Confluence and Figma clients
6. Start the REST API server (default port 8000)
7. Start Slack Socket Mode listener (if token configured)

The health check server runs on port 8080 (`GET /strike/health`).

### API-only mode

Run without Slack by omitting `SLACK_BOT_TOKEN`:

```bash
SLACK_BOT_TOKEN="" uv run strike
```

## Using Strike

### In Slack

1. Invite the bot to a channel (e.g. `/invite @Strike`).
2. Mention it with a question, e.g.  
   `@Strike Where is the login API defined?`  
   `@Strike What does the PRD say about feature X?`  
   `@Strike Which Figma file has the dashboard layout?`
3. Strike searches code, Confluence, Figma, Slack, and/or memory, then replies with concise answers and source links.
4. Reply in the thread for follow-ups; Strike maintains thread context for continuity.

### In Plan Mode

Add "plan:" to get an interactive plan before execution:

```
@Strike plan: fix the login bug
```

Strike shows a plan with buttons: **Proceed**, **Show More**, **Feedback**, **Cancel**.

### Via REST API

Send messages to `/api/v1/chat` with SSE streaming:

```bash
curl -N -X POST http://localhost:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <user-api-key>" \
  -d '{"message": "Where is the login API?", "conversation_id": "optional-id"}'
```

### API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/chat` | SSE streaming chat |
| GET | `/api/v1/conversations` | List conversations (cursor pagination) |
| POST | `/api/v1/conversations` | Create new conversation |
| GET | `/api/v1/conversations/{id}` | Get conversation with first 50 messages |
| DELETE | `/api/v1/conversations/{id}` | Delete conversation (owner only) |
| GET | `/api/v1/conversations/{id}/messages` | List messages with pagination |
| GET | `/api/v1/users/me` | Get current user profile |
| PATCH | `/api/v1/users/me` | Update user profile |

## Specialized Agents

Strike uses 10+ sub-agents optimized for specific tasks:

| Agent | Model | Purpose |
|-------|-------|---------|
| `code-explorer` | Haiku | READONLY code search and analysis |
| `slack-investigator` | Haiku | Slack history search and thread reading |
| `confluence-navigator` | Haiku | Confluence docs and images |
| `pr-analyst` | Haiku | GitHub PR discovery and analysis |
| `figma-inspector` | Haiku | Figma design browsing |
| `bug-detective` | Sonnet | Bug investigation via Jam + Grafana + code |
| `coding-agent` | Sonnet | Full coding - explore, write, test, ship |
| `planning-agent` | Sonnet | READONLY architecture and planning |
| `observability-agent` | Haiku | Grafana logs and dashboards |
| `lucid-explorer` | Sonnet | Lucid Charts search and visual analysis |

## Tools (what the agent can do)

| Category | Tool | Purpose |
|----------|------|---------|
| **Code** | `search_code` | Grep across cloned repos (regex, optional repo/glob). |
| | `read_file` | Read a file from a repo (optional line range). |
| | `list_files` | List files in a repo directory (optional glob). |
| **PRs** | `list_pull_requests` | List open PRs with optional keyword filter. |
| | `get_pull_request` | Get PR details by number. |
| | `get_pr_diff` | Get PR diff (file-level). |
| | `read_pr_file` | Read a file from PR head. |
| | `fetch_changelog_pr_diff` | Get PR diff filtered by app paths for monorepos. |
| **Confluence** | `search_confluence` | Search Confluence via CQL. |
| | `read_confluence_page` | Get Confluence page content by ID. |
| | `list_confluence_images` | List attachments on a page. |
| | `fetch_confluence_image` | Fetch image for visual analysis. |
| **Figma** | `browse_figma_files` | List Figma files in team/projects. |
| | `read_figma_file` | Read Figma file structure (optional node + comments). |
| **Lucid** | `search_lucid_documents` | Search Lucid Charts documents. |
| | `get_lucid_document` | Get document metadata. |
| | `get_lucid_document_pages` | List pages in a document. |
| | `export_lucid_diagram` | Export diagram as PNG. |
| **Grafana** | `query_grafana_logs` | Query Loki logs via LogQL. |
| | `search_grafana_dashboards` | Search dashboards. |
| **Slack** | `search_slack` | Search workspace messages (with Slack syntax). |
| | `read_slack_thread` | Read thread with auto-summarization. |
| | `resolve_slack_link` | Resolve permalinks to channel/message. |
| | `list_slack_channels` | List configured channels. |
| | `fetch_slack_image` | Fetch image from Slack. |
| | `fetch_slack_file` | Download file from Slack. |
| **Jam.dev** | `get_jam_details` | Get recording overview. |
| | `get_jam_console_logs` | Get browser console logs. |
| | `get_jam_network_requests` | Get network traffic. |
| | `get_jam_screenshot` | Get screenshots. |
| | `get_jam_user_events` | Get user interaction events. |
| | `get_jam_video_transcript` | Get video transcript. |
| | `analyze_jam_video` | AI analysis of recording. |
| **Memory** | `memory_search` | Search user's persistent memory. |
| | `memory_store` | Store a fact, correction, or mapping. |
| **Worktree** | `create_worktree` | Create isolated git worktree. |
| | `commit_and_pr` | Commit changes and create PR. |

## Database Models

Strike uses PostgreSQL with SQLAlchemy async models:

| Model | Description |
|-------|-------------|
| **User** | User accounts with email, display_name, Slack ID, JumpCloud SSO |
| **Conversation** | Chat sessions with source (SLACK/WEB/DESKTOP), status, Slack channel/thread |
| **Message** | Messages with role (user/assistant), sequence, JSONB metadata |
| **Part** | Fine-grained content blocks (text, reasoning, tool, file, file_diff, error, etc.) |
| **Memory** | User-scoped knowledge with PostgreSQL full-text search (TSVECTOR) |
| **SessionData** | Claude SDK session metadata - sdk_session_id, worktree_path, model, plan_mode |
| **ConversationAccess** | Multi-user access with roles (owner/participant/viewer) |

## Project structure

```
strike/
├── strike/
│   ├── main.py                 # Entry point - boots all services
│   ├── api/                    # FastAPI REST API
│   │   ├── routes/             # chat, conversations, messages, users endpoints
│   │   ├── app.py              # FastAPI app factory
│   │   ├── deps.py             # FastAPI dependencies (auth, session)
│   │   ├── schemas.py          # Pydantic request/response schemas
│   │   └── streaming.py        # SSE formatting, message persistence
│   ├── agents/                 # Claude SDK agents
│   │   ├── definitions.py      # Sub-agent definitions (10+ agents)
│   │   ├── runner.py           # Transport-agnostic async runner
│   │   └── sdk_session.py      # SDK session manager
│   ├── common/
│   │   ├── context.py          # ContextVars (user_id, thread_ts)
│   │   ├── config/             # Settings and config loading
│   │   └── formatting/         # Slack formatting utilities
│   ├── db/
│   │   ├── models/             # SQLAlchemy models (User, Conversation, Message, Part, Memory, SessionData)
│   │   ├── repositories/       # Data access layer
│   │   └── engine.py           # Async SQLAlchemy engine (PostgreSQL)
│   ├── handlers/
│   │   ├── slack.py            # Slack app entry point
│   │   ├── slack_events.py     # Event handling (messages, mentions, edits)
│   │   ├── slack_actions.py    # Interactive components (buttons, modals)
│   │   ├── slack_helpers.py    # Utilities, Jam detection, message parsing
│   │   ├── agent_runner.py     # Slack-specific agent runner
│   │   ├── stream_manager.py   # Real-time stream session
│   │   ├── delivery.py         # Response delivery to Slack
│   │   ├── plan_buttons.py    # Plan mode button UI
│   │   ├── question_blocks.py  # Question modal UI
│   │   └── question_registry.py # User question registry
│   ├── infra/
│   │   ├── health.py           # Health check server (port 8080) + GitHub webhook
│   │   ├── telemetry.py        # OpenTelemetry (query count, errors, tokens, cost)
│   │   └── tracing.py          # MLflow tracing setup
│   ├── services/
│   │   ├── app_services.py     # Shared services container
│   │   ├── memory/             # PostgreSQL-backed memory store
│   │   ├── confluence/         # Confluence client (pages, images)
│   │   ├── figma/              # Figma client
│   │   ├── github/             # GitHub client (PRs, releases, workflows)
│   │   ├── slack/              # Slack client, search, threads, links
│   │   ├── jam/                # Jam.dev client for bug automation
│   │   ├── grafana/            # Grafana/Loki client
│   │   ├── lucid/              # Lucid Charts client
│   │   ├── release_notes.py    # AI release notes generation
│   │   ├── worktree.py         # Git worktree management
│   │   ├── repo_manager.py     # Repo cloning and sync
│   │   ├── git_ops.py          # Git commit, push, PR creation
│   │   └── title_generator.py  # Haiku-based title generation
│   ├── tools/
│   │   ├── dispatcher.py       # Tool routing to services
│   │   ├── schemas.py          # Tool schemas and validation
│   │   ├── mcp_server.py       # MCP server (call_tool/list_tools)
│   │   ├── truncation.py       # Result truncation for large outputs
│   │   └── ask_user.py         # Ask user question tool
│   └── prompts/
│       └── builder.py          # System prompt construction
├── config/
│   ├── repos.yaml              # Repositories and changelog config
│   └── slack.yaml              # Slack channels config
├── data/                       # Runtime data (SQLite fallback, etc.)
├── repos/                      # Cloned GitHub repos
├── worktrees/                  # Git worktrees for coding
├── .env.example
├── pyproject.toml
└── README.md
```

## License

See the repository for license information.
