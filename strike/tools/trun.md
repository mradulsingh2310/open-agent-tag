  ---
  ★ Insight ─────────────────────────────────────
  The architecture reveals a layered truncation system — each tool has its own declared limit, but there's a global cap on top, plus a separate "persisted output" fallback. The Bash tool is uniquely
  special because it has two different size concepts: the result size sent to the model (30K chars via maxResultSizeChars) AND the raw output capture limit (30K default, 150K max via env var).
  ─────────────────────────────────────────────────

  Complete Tool-Level Token/Char Limits (v2.1.63)

  The Truncation Pipeline

  Every tool result goes through this chain:

  Raw Output → Tool's maxResultSizeChars → Global Cap (50K) → Persist-to-disk if over → 2K preview inline

  Per-Tool maxResultSizeChars (Complete List)

  ┌────────────────────────────┬────────────────┬──────────────────────────────────┐
  │            Tool            │ Declared Limit │ Effective (after 50K global cap) │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ Grep                       │ 20,000         │ 20,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ Bash                       │ 30,000         │ 30,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ Read                       │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ Edit                       │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ Write                      │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ Glob                       │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ Agent                      │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ Skill                      │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ WebFetch                   │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ WebSearch                  │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ TodoWrite                  │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ NotebookEdit               │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ AskUserQuestion            │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ EnterPlanMode              │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ EnterWorktree              │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ TaskCreate/Get/Update/List │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ TaskStop                   │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ TaskOutput                 │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ TeamCreate                 │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ TeamDelete                 │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ SendMessage                │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ LSP                        │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ ToolSearch                 │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ StructuredOutput           │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ ExitPlanMode               │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ MCP tools (all)            │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ ReadMcpResourceTool        │ 100,000        │ 50,000                           │
  ├────────────────────────────┼────────────────┼──────────────────────────────────┤
  │ ListMcpResourcesTool       │ 100,000        │ 50,000                           │
  └────────────────────────────┴────────────────┴──────────────────────────────────┘

  Truncation Flow (Yq4 function)

  1. If content is an image → return untouched (no truncation)
  2. If string length ≤ min(tool.maxResultSizeChars, 50000) → return as-is
  3. If over limit:
     a. Persist full output to disk: .claude/projects/.../tool-results/<id>.txt
     b. Return inline: first 2,000 chars as preview wrapped in <persisted-output> tags
     c. Log telemetry (original size vs persisted size, estimated tokens at 4 chars/token)

  Bash Tool: Two-Layer Limiting

  The Bash tool has a separate raw output capture limit before maxResultSizeChars even applies:

  ┌──────────────────────────────────────┬─────────────────┬─────────────────────┬────────────────────────┐
  │               Constant               │     Default     │    Max (env cap)    │      Env Override      │
  ├──────────────────────────────────────┼─────────────────┼─────────────────────┼────────────────────────┤
  │ Raw output capture (I38)             │ 30,000 chars    │ 150,000 chars (h38) │ BASH_MAX_OUTPUT_LENGTH │
  ├──────────────────────────────────────┼─────────────────┼─────────────────────┼────────────────────────┤
  │ Result to model (maxResultSizeChars) │ 30,000 chars    │ 50,000 (global)     │ —                      │
  ├──────────────────────────────────────┼─────────────────┼─────────────────────┼────────────────────────┤
  │ Max file size for overflow (sE5)     │ 8,388,608 (8MB) │ —                   │ —                      │
  ├──────────────────────────────────────┼─────────────────┼─────────────────────┼────────────────────────┤
  │ Ring buffer size (eE5)               │ 4,096           │ —                   │ —                      │
  ├──────────────────────────────────────┼─────────────────┼─────────────────────┼────────────────────────┤
  │ Max recent lines for overflow (tE5)  │ 1,000           │ —                   │ —                      │
  └──────────────────────────────────────┴─────────────────┴─────────────────────┴────────────────────────┘

  The ka() resolver function works like:
  ka("BASH_MAX_OUTPUT_LENGTH", env_value, default=30000, max=150000)
    → if env not set: use 30000
    → if env set but > 150000: cap at 150000
    → if env set and valid: use that value

  When Bash output overflows, it saves to a temp file and returns the last 5 recent chunks (via a ring buffer) + a truncation notice.

  Read Tool: Multi-Dimensional Limits

  ┌──────────┬───────────────────────┬─────────────────────────────────────────────────┐
  │ Constant │         Value         │                     Purpose                     │
  ├──────────┼───────────────────────┼─────────────────────────────────────────────────┤
  │ me9      │ 25,000 tokens         │ Max output tokens per file read                 │
  ├──────────┼───────────────────────┼─────────────────────────────────────────────────┤
  │ JN8      │ 262,144 bytes (256KB) │ Max file size in bytes                          │
  ├──────────┼───────────────────────┼─────────────────────────────────────────────────┤
  │ tg5      │ 2,000 chars           │ Max chars per line (lines longer are truncated) │
  ├──────────┼───────────────────────┼─────────────────────────────────────────────────┤
  │ qb6      │ 2,000 lines           │ Default line limit (first N lines)              │
  ├──────────┼───────────────────────┼─────────────────────────────────────────────────┤
  │ ZM6      │ 20 pages              │ Max PDF pages per request                       │
  └──────────┴───────────────────────┴─────────────────────────────────────────────────┘

  Token estimation: chars / 4 for most files, chars / 2 for JSON files (since JSON has more structural tokens per char).

  Override with: CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS=<number>

  Other Limits

  ┌─────────────────────────────────┬─────────────────────────────────────────────┬────────────────────────────────┐
  │              Limit              │                    Value                    │          Env Override          │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ Global tool result cap (eG8)    │ 50,000 chars                                │ —                              │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ Fallback max (qq4)              │ 400,000 chars                               │ —                              │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ Preview size (zD1)              │ 2,000 chars                                 │ —                              │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ Tokens per image/document (cv8) │ 2,000 tokens (estimate)                     │ —                              │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ Telemetry chars-per-token (AZ8) │ 4                                           │ —                              │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ WebSearch max uses per turn     │ 8                                           │ —                              │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ Task output default (JB8)       │ 32,000 chars                                │ TASK_MAX_OUTPUT_LENGTH         │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ Task output max cap (jB8)       │ 160,000 chars                               │ —                              │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ MCP output tokens               │ 25,000                                      │ MAX_MCP_OUTPUT_TOKENS          │
  ├─────────────────────────────────┼─────────────────────────────────────────────┼────────────────────────────────┤
  │ Slash command char budget       │ contextTokens * 4 * 0.02 or 16,000 fallback │ SLASH_COMMAND_TOOL_CHAR_BUDGET │
  └─────────────────────────────────┴─────────────────────────────────────────────┴────────────────────────────────┘

  ★ Insight ─────────────────────────────────────
  Key takeaways for practical use:
  - Grep is the most aggressively limited at 20K chars — that's why large grep results get truncated so often. Use head_limit to control output proactively.
  - Bash at 30K is the second most limited. For large build outputs, set BASH_MAX_OUTPUT_LENGTH up to 150K.
  - Every other tool effectively caps at 50K chars, but when that's exceeded, the full output is still accessible on disk — the model just sees a 2K preview.
  - Read tool has the most complex limiting: file size (256KB), line count (2K default), line length (2K chars/line), AND token budget (25K tokens). Any of these can be the binding constraint.
  ─────────────────────────────────────────────────