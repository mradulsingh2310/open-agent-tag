"""Release notes agent — AI-powered changelog generation via Claude Agent SDK."""

from __future__ import annotations

import logging

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient
from claude_agent_sdk.types import AssistantMessage, ResultMessage, TextBlock, ToolUseBlock

from open_agent_tag.agents.definitions import CODE_EXPLORER
from open_agent_tag.agents.sdk_hooks import build_hooks
from open_agent_tag.common.config import Settings
from open_agent_tag.common.cost import CostTracker
from open_agent_tag.common.llm_settings import build_model_env
from open_agent_tag.tools.dispatcher import ToolDispatcher
from open_agent_tag.tools.mcp_server import create_open_agent_tag_mcp_server

log = logging.getLogger("open_agent_tag.agents.release_notes")


async def run_release_notes_agent(
    *,
    config: Settings,
    dispatcher: ToolDispatcher,
    tracker: CostTracker,
    system_prompt: str,
    user_message: str,
) -> str:
    """Run the release notes agent loop via the Claude Agent SDK.

    Creates a scoped MCP server with only changelog + code tools,
    and uses the SDK's built-in Task tool for sub-agent exploration.
    """
    tracker.set_phase("generation")

    mcp_server = create_open_agent_tag_mcp_server(
        dispatcher,
        tool_sets={"changelog", "code"},
    )

    env = build_model_env(config.changelog_model, config.proxy_port)

    hooks = build_hooks()

    options = ClaudeAgentOptions(
        mcp_servers={"open_agent_tag": mcp_server},
        allowed_tools=["mcp__open_agent_tag__*", "Task"],
        permission_mode="bypassPermissions",
        model=config.changelog_model,
        system_prompt=system_prompt,
        hooks=hooks,
        agents={"code-explorer": CODE_EXPLORER},
        max_turns=config.changelog_max_tool_rounds * 2,
        env=env,
        max_buffer_size=10_000_000,
    )

    final_text = ""
    async with ClaudeSDKClient(options=options) as client:
        await client.query(user_message)
        async for msg in client.receive_response():
            if isinstance(msg, AssistantMessage):
                for block in msg.content:
                    if isinstance(block, TextBlock):
                        final_text = block.text
                    elif isinstance(block, ToolUseBlock):
                        log.info("Tool call: %s(%s)", block.name, block.input)
            elif isinstance(msg, ResultMessage):
                if msg.total_cost_usd:
                    log.info("Release notes cost: $%.4f", msg.total_cost_usd)

    return final_text
