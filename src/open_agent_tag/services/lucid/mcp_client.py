"""Python MCP client for the Lucid MCP server.

Connects to https://mcp.lucid.app/mcp via SSE transport, discovers
available tools, and exposes them as async methods that the Open Agent Tag
ToolDispatcher can call — same pattern as Confluence, Grafana, etc.
"""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from open_agent_tag.services.lucid.oauth import LucidTokenManager

log = logging.getLogger("open_agent_tag.lucid.mcp")


class LucidMcpClient:
    """Wraps the Lucid MCP server as a Python client."""

    def __init__(self, server_url: str, token_manager: LucidTokenManager) -> None:
        self._server_url = server_url
        self._token_manager = token_manager
        self._tools: dict[str, Any] = {}

    async def connect(self) -> None:
        """Connect to Lucid MCP, discover tools, and cache tool list."""
        log.info("Connecting to Lucid MCP server: %s", self._server_url)
        async with self._session() as session:
            result = await session.list_tools()
            self._tools = {tool.name: tool for tool in result.tools}
            log.info(
                "Lucid MCP connected — %d tools available: %s",
                len(self._tools),
                list(self._tools.keys()),
            )

    @asynccontextmanager
    async def _session(self):
        """Create a connected MCP session with a fresh access token."""
        token = await self._token_manager.get_access_token()
        headers = {"Authorization": f"Bearer {token}"}
        async with streamablehttp_client(self._server_url, headers=headers) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session

    async def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> str:
        """Call a Lucid MCP tool by name and return the text result."""
        if not self._tools:
            return "Lucid MCP not connected. No tools available."

        if tool_name not in self._tools:
            available = ", ".join(self._tools.keys())
            return f"Unknown Lucid MCP tool '{tool_name}'. Available: {available}"

        log.info("Calling Lucid MCP tool: %s(%s)", tool_name, json.dumps(arguments or {}))
        async with self._session() as session:
            result = await session.call_tool(tool_name, arguments=arguments or {})

        # Extract text from result content blocks
        parts = []
        for block in result.content:
            if hasattr(block, "text"):
                parts.append(block.text)
            elif hasattr(block, "data"):
                parts.append(f"[Binary data: {block.mimeType}]")
        return "\n".join(parts) if parts else "Tool returned empty result."

    def get_tool_names(self) -> list[str]:
        """Return list of available Lucid MCP tool names."""
        return list(self._tools.keys())

    def get_tool_descriptions(self) -> dict[str, str]:
        """Return tool name → description mapping for catalog generation."""
        return {
            name: tool.description or "No description"
            for name, tool in self._tools.items()
        }
