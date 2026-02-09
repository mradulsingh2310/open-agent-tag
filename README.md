# Strike

**Strike** is an AI assistant that lives in Slack and answers questions by cross-referencing your team’s **code**, **docs**, and **designs**. It uses Claude (Anthropic) with a tool-calling loop to search and read from GitHub repos, Confluence, and Figma, and keeps a small memory store so it can remember corrections and useful mappings.

## Features

- **Code** — Search and read files from GitHub repositories cloned locally (grep-style search, read by path/line range, list directories).
- **Docs** — Search Confluence (CQL) and read page content (PRDs, RFCs, runbooks).
- **Design** — Search Figma files/components and read file structure and comments.
- **Memory** — Persistent store so Strike can remember facts, corrections, and mappings (e.g. “X is implemented in repo Y, file Z”) for future answers.
- **Slack** — Mention the bot in any channel or thread; it replies with concise, source-linked answers in Slack’s mrkdwn format.

## Prerequisites

- **Python 3.11+**
- **Slack app** with Bot Token and App-Level Token (Socket Mode)
- **Anthropic API key** (Claude)
- **Confluence** base URL and API credentials (email + API token)
- **Figma** access token and team ID
- **GitHub token** (optional but recommended for private repos)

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
| `COMPANY_NAME` | Your company/team name (used in the system prompt) |

Optional:

- `GITHUB_TOKEN` — For private repos; improves clone/auth.

### 2. Repos and settings: `config/repos.yaml`

Define which repositories to clone and optional agent/sync settings:

```yaml
repos:
  - name: MyBackend
    url: https://github.com/your-org/backend.git
    branch: main
    description: "Backend API and business logic."
  - name: MyFrontend
    url: https://github.com/your-org/frontend.git
    branch: main
    description: "Web app UI."

settings:
  claude_model: claude-sonnet-4-5-20250929
  max_tool_rounds: 30
  sync_interval_seconds: 900
  stale_threshold_seconds: 300

figma:
  project_ids: []   # Optional: limit Figma search to these project IDs
```

- **repos** — List of `name`, `url`, `branch`, and `description`. Strike clones them into `repos/` and uses them for code search and file reads.
- **settings** — Optional; tune model, tool rounds, and sync/stale thresholds.
- **figma** — Optional; restrict Figma search to specific project IDs.

## Running Strike

From the project root:

```bash
# With uv
uv run strike

# Or after pip install -e .
strike
```

Strike will:

1. Load `.env` and `config/repos.yaml`
2. Create `data/` and `repos/` if needed
3. Initialize the SQLite memory store (`data/strike.db`)
4. Clone or update repos into `repos/`
5. Verify Confluence and Figma clients
6. Start the Slack Socket Mode listener

Keep the process running; the bot will respond when mentioned in Slack.

## Using Strike in Slack

1. Invite the bot to a channel (e.g. `/invite @Strike`).
2. Mention it with a question, e.g.  
   `@Strike Where is the login API defined?`  
   `@Strike What does the PRD say about feature X?`  
   `@Strike Which Figma file has the dashboard layout?`
3. Strike will search code, Confluence, and/or Figma (and memory), then reply in the same thread with a concise answer and links to sources.
4. Reply in the thread for follow-ups; Strike uses thread context for continuity.

## Tools (what the agent can do)

| Tool | Purpose |
|------|---------|
| `search_code` | Grep across cloned repos (regex, optional repo/glob). |
| `read_file` | Read a file from a repo (optional line range). |
| `list_files` | List files in a repo directory (optional glob). |
| `search_confluence` | Search Confluence via CQL. |
| `read_confluence_page` | Get Confluence page content by ID. |
| `search_figma` | Search Figma files/components by name. |
| `read_figma_file` | Read a Figma file (optional node + comments). |
| `memory_search` | Search Strike’s persistent memory. |
| `memory_store` | Store a fact, correction, or mapping. |

The system prompt instructs Strike to cite sources with GitHub/Confluence/Figma links, use Slack mrkdwn (e.g. `<url|text>` for links), and to batch independent tool calls.

## Project structure

```
strike/
├── config/
│   └── repos.yaml          # Repos list, settings, Figma project IDs
├── data/                   # Created at runtime (SQLite DB, etc.)
├── repos/                  # Cloned GitHub repos
├── strike/
│   ├── main.py             # Entry point: load config, start services, Slack
│   ├── agent.py            # Claude tool_use loop
│   ├── slack_handler.py    # Slack Bolt app, mention handler, threading
│   ├── system_prompt.py    # System prompt with repo list and guidelines
│   ├── tools.py            # Tool schemas and ToolDispatcher
│   ├── services/
│   │   ├── confluence_client.py
│   │   ├── figma_client.py
│   │   ├── memory.py       # SQLite-backed memory store
│   │   └── repo_manager.py # Clone, sync, search, read files
│   └── utils/
│       ├── config.py       # Settings, load_config(), repos.yaml parsing
│       └── formatting.py   # Response formatting / chunking for Slack
├── .env.example
├── pyproject.toml
└── README.md
```

## License

See the repository for license information.
