"""HTTP client for the Jam.dev MCP API.

Calls the Jam MCP server at https://mcp.jam.dev/mcp using JSON-RPC
``tools/call`` requests.  Each public method maps to one Jam MCP tool.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import aiohttp

log = logging.getLogger("open_agent_tag.jam")

_BASE_URL = "https://mcp.jam.dev/mcp"


class JamClient:
    """HTTP client wrapping the Jam.dev MCP REST API."""

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._session: aiohttp.ClientSession | None = None
        self._request_id = 0
        self._mcp_session_id: str | None = None

    async def _initialize(self) -> None:
        """Initialize MCP session by calling the initialize endpoint.

        The Jam.dev MCP API requires a session ID from the initialize
        handshake. This session ID is returned in the Mcp-Session-Id
        response header and must be included in all subsequent requests.
        """
        if self._mcp_session_id is not None:
            return  # Already initialized

        # Create a temporary session for the initialize call
        temp_session = aiohttp.ClientSession(
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._api_key}",
            }
        )

        try:
            payload = {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {
                        "name": "open-agent-tag",
                        "version": "1.0.0",
                    },
                },
            }

            async with temp_session.post(_BASE_URL, json=payload) as resp:
                if resp.status != 200:
                    body = await resp.text()
                    log.error("Jam MCP initialize failed %d: %s", resp.status, body[:500])
                    raise RuntimeError(f"Failed to initialize Jam MCP session: {resp.status}")

                # Extract session ID from response header
                self._mcp_session_id = resp.headers.get("Mcp-Session-Id")
                if not self._mcp_session_id:
                    log.error("No Mcp-Session-Id header in initialize response")
                    raise RuntimeError("Jam MCP API did not return a session ID")

                log.info("Initialized Jam MCP session: %s", self._mcp_session_id)
        finally:
            await temp_session.close()

    async def _get_session(self) -> aiohttp.ClientSession:
        # Ensure we have a session ID before creating the client session
        if self._mcp_session_id is None:
            await self._initialize()

        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self._api_key}",
                    "Mcp-Session-Id": self._mcp_session_id or "",
                }
            )
        return self._session

    def _parse_sse_response(self, text: str) -> dict[str, Any]:
        """Parse Server-Sent Events (SSE) format response.

        Jam MCP returns responses in SSE format:
            event: message
            data: {"jsonrpc": "2.0", ...}
        """
        events = text.strip().split("\n\n")
        for event in events:
            data_line = None
            for line in event.split("\n"):
                if line.startswith("data: "):
                    data_line = line[6:]  # Remove "data: " prefix
                    break

            if data_line:
                try:
                    return json.loads(data_line)
                except json.JSONDecodeError as e:
                    log.error("Failed to parse SSE data line: %s", e)
                    return {"error": {"message": f"Invalid JSON in SSE response: {e}"}}

        return {"error": {"message": "No data line found in SSE response"}}

    async def _call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        """Send a JSON-RPC ``tools/call`` request to the Jam MCP server."""
        self._request_id += 1
        payload = {
            "jsonrpc": "2.0",
            "id": self._request_id,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments,
            },
        }

        session = await self._get_session()
        async with session.post(_BASE_URL, json=payload) as resp:
            if resp.status != 200:
                body = await resp.text()
                log.error("Jam MCP %s returned %d: %s", tool_name, resp.status, body[:500])
                return f"Jam API error ({resp.status}): {body[:500]}"

            # Parse SSE format response (text/event-stream)
            text = await resp.text()
            data = self._parse_sse_response(text)

        if "error" in data:
            err = data["error"]
            return f"Jam MCP error: {err.get('message', err)}"

        result = data.get("result", {})
        content = result.get("content", [])
        return content

    def _extract_text(self, content: list[dict]) -> str:
        """Extract text blocks from MCP content response."""
        if isinstance(content, str):
            return content
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block["text"])
        return "\n".join(parts) if parts else json.dumps(content, indent=2)

    async def get_details(self, jam_id: str) -> str:
        """Get an overview of a Jam recording (reporter, description, etc.)."""
        content = await self._call_tool("getDetails", {"jamId": jam_id})
        return self._extract_text(content)

    async def get_console_logs(self, jam_id: str, level: str | None = None) -> str:
        """Get browser console logs from a Jam recording."""
        args: dict[str, Any] = {"jamId": jam_id}
        if level:
            args["level"] = level
        content = await self._call_tool("getConsoleLogs", args)
        return self._extract_text(content)

    async def get_network_requests(self, jam_id: str, status: str | None = None) -> str:
        """Get network requests captured in a Jam recording."""
        args: dict[str, Any] = {"jamId": jam_id}
        if status:
            args["status"] = status
        content = await self._call_tool("getNetworkRequests", args)
        return self._extract_text(content)

    async def get_screenshot(self, jam_id: str) -> list[dict]:
        """Get screenshot from a Jam recording. Returns image content blocks."""
        content = await self._call_tool("getScreenshots", {"jamId": jam_id})
        if isinstance(content, str):
            return [{"type": "text", "text": content}]
        return content

    async def get_user_events(self, jam_id: str) -> str:
        """Get user interaction events (clicks, inputs, navigations)."""
        content = await self._call_tool("getUserEvents", {"jamId": jam_id})
        return self._extract_text(content)

    async def get_metadata(self, jam_id: str) -> str:
        """Get metadata (browser, OS, URL, etc.) from a Jam recording."""
        content = await self._call_tool("getMetadata", {"jamId": jam_id})
        return self._extract_text(content)

    async def get_video_transcript(self, jam_id: str) -> str:
        """Get the video transcript from a Jam recording."""
        content = await self._call_tool("getVideoTranscript", {"jamId": jam_id})
        return self._extract_text(content)

    async def analyze_video(self, jam_id: str) -> str:
        """Get AI analysis of the Jam recording video."""
        content = await self._call_tool("analyzeVideo", {"jamId": jam_id})
        return self._extract_text(content)

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
