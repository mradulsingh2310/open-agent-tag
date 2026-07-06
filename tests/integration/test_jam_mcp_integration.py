"""Integration test for Jam MCP API authentication flow.

This test diagnoses why the Jam MCP API returns "Mcp-Session-Id header is required"
by testing the full initialize -> call flow with detailed debugging.

To run:
    JAM_API_KEY=your_key python -m pytest tests/integration/test_jam_mcp_integration.py -v -s

Or with env file:
    set -a && source .env && set +a && python -m pytest tests/integration/test_jam_mcp_integration.py -v -s
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from typing import Any

import aiohttp
import pytest

# Configure detailed logging
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("test.jam_mcp")

_JAM_MCP_URL = "https://mcp.jam.dev/mcp"


class JamMCPDebugger:
    """Debug client that logs every step of the MCP flow."""

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._session_id: str | None = None
        self._request_id = 0
        self._history: list[dict] = []

    async def _initialize(self) -> dict[str, Any]:
        """Step 1: Initialize MCP session and capture session ID."""
        log.info("=" * 60)
        log.info("STEP 1: INITIALIZE MCP SESSION")
        log.info("=" * 60)

        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }

        payload = {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {
                    "name": "open-agent-tag-debug",
                    "version": "1.0.0",
                },
            },
        }

        log.info("Request URL: %s", _JAM_MCP_URL)
        log.info("Request Headers: %s", json.dumps(headers, indent=2))
        log.info("Request Payload: %s", json.dumps(payload, indent=2))

        async with aiohttp.ClientSession() as session:
            async with session.post(
                _JAM_MCP_URL,
                headers=headers,
                json=payload,
            ) as resp:
                status = resp.status
                response_headers = dict(resp.headers)
                body = await resp.text()

                log.info("Response Status: %d", status)
                log.info("Response Headers: %s", json.dumps(response_headers, indent=2))
                log.info("Response Body (first 2000 chars): %s", body[:2000])

                # Try to parse as JSON
                try:
                    body_json = json.loads(body)
                    log.info("Response Body JSON: %s", json.dumps(body_json, indent=2))
                except json.JSONDecodeError:
                    log.warning("Response body is not valid JSON")

                # Extract session ID
                self._session_id = resp.headers.get("Mcp-Session-Id")
                log.info("Extracted Mcp-Session-Id: %s", self._session_id)

                self._history.append(
                    {
                        "step": "initialize",
                        "request_headers": headers,
                        "request_payload": payload,
                        "response_status": status,
                        "response_headers": response_headers,
                        "response_body": body[:5000],
                        "session_id_extracted": self._session_id,
                    }
                )

                if status != 200:
                    raise RuntimeError(f"Initialize failed with status {status}: {body[:500]}")

                if not self._session_id:
                    raise RuntimeError(
                        "No Mcp-Session-Id in initialize response! "
                        "Headers received: " + json.dumps(response_headers)
                    )

                return self._history[-1]

    async def _call_tool_without_session(self, tool_name: str, arguments: dict) -> dict[str, Any]:
        """Test what happens when we call without session ID (should fail)."""
        log.info("=" * 60)
        log.info("STEP 2a: CALL WITHOUT SESSION ID (should fail)")
        log.info("=" * 60)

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

        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
            # Intentionally missing: "Mcp-Session-Id"
        }

        log.info("Request Headers (NO session ID): %s", json.dumps(headers, indent=2))
        log.info("Request Payload: %s", json.dumps(payload, indent=2))

        async with aiohttp.ClientSession() as session:
            async with session.post(
                _JAM_MCP_URL,
                headers=headers,
                json=payload,
            ) as resp:
                status = resp.status
                body = await resp.text()

                log.info("Response Status: %d", status)
                log.info("Response Body: %s", body[:2000])

                self._history.append(
                    {
                        "step": "call_without_session",
                        "request_headers": headers,
                        "request_payload": payload,
                        "response_status": status,
                        "response_body": body[:5000],
                    }
                )

                return self._history[-1]

    async def _call_tool_with_session(self, tool_name: str, arguments: dict) -> dict[str, Any]:
        """Test what happens when we call WITH session ID (should succeed)."""
        log.info("=" * 60)
        log.info("STEP 2b: CALL WITH SESSION ID (should succeed)")
        log.info("=" * 60)

        if not self._session_id:
            raise RuntimeError("Cannot call tool: no session ID available")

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

        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
            "Mcp-Session-Id": self._session_id,
        }

        log.info(
            "Request Headers (WITH session ID %s...): %s",
            self._session_id[:20],
            json.dumps(headers, indent=2),
        )
        log.info("Request Payload: %s", json.dumps(payload, indent=2))

        async with aiohttp.ClientSession() as session:
            async with session.post(
                _JAM_MCP_URL,
                headers=headers,
                json=payload,
            ) as resp:
                status = resp.status
                body = await resp.text()

                log.info("Response Status: %d", status)
                log.info("Response Body: %s", body[:2000])

                # Try to parse as JSON
                try:
                    body_json = json.loads(body)
                    log.info("Response JSON: %s", json.dumps(body_json, indent=2))
                except json.JSONDecodeError:
                    log.warning("Response body is not valid JSON")

                self._history.append(
                    {
                        "step": "call_with_session",
                        "request_headers": headers,
                        "request_payload": payload,
                        "response_status": status,
                        "response_body": body[:5000],
                    }
                )

                return self._history[-1]

    def get_summary(self) -> dict[str, Any]:
        """Return a summary of all operations."""
        return {
            "api_key_present": bool(self._api_key),
            "api_key_length": len(self._api_key) if self._api_key else 0,
            "session_id_present": bool(self._session_id),
            "session_id": self._session_id[:20] + "..." if self._session_id else None,
            "history": self._history,
        }


@pytest.fixture
def api_key() -> str:
    """Get JAM_API_KEY from environment."""
    key = os.environ.get("JAM_API_KEY", "")
    if not key:
        pytest.skip("JAM_API_KEY environment variable not set")
    return key


@pytest.fixture
def jam_id() -> str:
    """Get test jam ID - the one from the bug report."""
    # The jam ID from the user's URL: https://jam.dev/c/e4841984-3b55-4d5f-9d03-55009fb1d018
    return "e4841984-3b55-4d5f-9d03-55009fb1d018"


class TestJamMCPAuthFlow:
    """Test the complete Jam MCP authentication flow."""

    @pytest.mark.asyncio
    async def test_01_initialize_returns_session_id(self, api_key: str) -> None:
        """Test that initialize returns a valid Mcp-Session-Id."""
        debugger = JamMCPDebugger(api_key)

        result = await debugger._initialize()

        assert result["response_status"] == 200, (
            f"Initialize failed: {result['response_body'][:500]}"
        )
        assert result["session_id_extracted"] is not None, (
            f"No Mcp-Session-Id in response headers: {result['response_headers']}"
        )
        assert len(result["session_id_extracted"]) > 0, "Mcp-Session-Id is empty"

        log.info("SUCCESS: Got session ID: %s...", result["session_id_extracted"][:20])

    @pytest.mark.asyncio
    async def test_02_call_without_session_fails(self, api_key: str) -> None:
        """Test that calling without session ID returns the expected error."""
        debugger = JamMCPDebugger(api_key)
        await debugger._initialize()

        result = await debugger._call_tool_without_session(
            "getJamDetails", {"jamId": "test-jam-id"}
        )

        # This should fail with 400 or 401 and mention Mcp-Session-Id
        log.info("Status without session: %d", result["response_status"])
        log.info("Body without session: %s", result["response_body"][:500])

        # We expect an error about missing session ID
        assert result["response_status"] in [400, 401, 403, 500], (
            f"Expected auth error, got {result['response_status']}"
        )

    @pytest.mark.asyncio
    async def test_03_call_with_session_succeeds(self, api_key: str, jam_id: str) -> None:
        """Test that calling WITH session ID succeeds for the actual jam ID."""
        debugger = JamMCPDebugger(api_key)
        await debugger._initialize()

        result = await debugger._call_tool_with_session("getJamDetails", {"jamId": jam_id})

        status = result["response_status"]
        body = result["response_body"]

        log.info("Status with session: %d", status)
        log.info("Body with session: %s", body[:1000])

        if status == 200:
            # Parse and check the result
            try:
                body_json = json.loads(body)
                if "result" in body_json:
                    log.info("SUCCESS: Got jam details!")
                elif "error" in body_json:
                    log.error("Got JSON-RPC error: %s", body_json["error"])
            except json.JSONDecodeError:
                log.warning("Could not parse response as JSON")
        else:
            log.error("Failed with status %d: %s", status, body[:500])

        # Don't assert on jam content (might be restricted), but the call should work
        assert status == 200, f"Expected 200, got {status}: {body[:500]}"

    @pytest.mark.asyncio
    async def test_04_full_flow_with_actual_jam_client(self, api_key: str, jam_id: str) -> None:
        """Test using the actual JamClient to verify it works correctly."""
        from open_agent_tag.services.jam.client import JamClient

        client = JamClient(api_key)

        try:
            # This should handle the initialize -> call flow automatically
            result = await client.get_details(jam_id)
            log.info("JamClient result: %s", result[:1000] if isinstance(result, str) else result)

            # If we get here without exception, the flow worked
            assert isinstance(result, str), f"Expected string result, got {type(result)}"
            assert len(result) > 0, "Empty result from JamClient"

            # Verify we got actual Jam data (JSON response with jamId)
            assert "jamId" in result or "error" not in result.lower(), (
                f"Got error or invalid response: {result[:500]}"
            )

        except RuntimeError as e:
            log.error("JamClient failed: %s", e)
            raise
        finally:
            await client.close()

    @pytest.mark.asyncio
    async def test_05_diagnose_session_header_case_sensitivity(self, api_key: str) -> None:
        """Test different case variations of the Mcp-Session-Id header."""
        log.info("=" * 60)
        log.info("TESTING HEADER CASE SENSITIVITY")
        log.info("=" * 60)

        debugger = JamMCPDebugger(api_key)
        await debugger._initialize()

        variations = [
            ("Mcp-Session-Id", "correct"),
            ("mcp-session-id", "lowercase"),
            ("MCP-SESSION-ID", "uppercase"),
            ("mcp-session_id", "mixed"),
        ]

        for header_name, desc in variations:
            log.info("Testing header variation: %s (%s)", header_name, desc)

            payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "getJamDetails",
                    "arguments": {"jamId": "test"},
                },
            }

            headers = {
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
                header_name: debugger._session_id or "",
            }

            async with aiohttp.ClientSession() as session:
                async with session.post(
                    _JAM_MCP_URL,
                    headers=headers,
                    json=payload,
                ) as resp:
                    status = resp.status
                    body = await resp.text()
                    log.info(
                        "  Status: %d - %s",
                        status,
                        "OK" if status == 200 else f"FAIL: {body[:200]}",
                    )


class TestJamMCPEdgeCases:
    """Test edge cases and error scenarios."""

    @pytest.mark.asyncio
    async def test_invalid_api_key(self) -> None:
        """Test that invalid API key is properly rejected."""
        debugger = JamMCPDebugger("invalid-key-12345")

        try:
            await debugger._initialize()
            # If we get here, check what happened
            log.warning("Initialize succeeded with invalid key - unexpected!")
        except RuntimeError as e:
            log.info("Expected failure with invalid key: %s", e)
            # This is expected

    @pytest.mark.asyncio
    async def test_session_reuse(self, api_key: str) -> None:
        """Test that a session ID can be reused for multiple calls."""
        debugger = JamMCPDebugger(api_key)
        await debugger._initialize()

        # Make multiple calls with same session
        for i in range(3):
            log.info("Making call %d with same session...", i + 1)
            result = await debugger._call_tool_with_session(
                "getJamDetails", {"jamId": "e4841984-3b55-4d5f-9d03-55009fb1d018"}
            )
            log.info("Call %d status: %d", i + 1, result["response_status"])


if __name__ == "__main__":
    # Run directly without pytest for quick debugging
    api_key = os.environ.get("JAM_API_KEY", "")
    if not api_key:
        print("ERROR: Set JAM_API_KEY environment variable")
        sys.exit(1)

    jam_id = "e4841984-3b55-4d5f-9d03-55009fb1d018"

    async def main():
        debugger = JamMCPDebugger(api_key)

        # Run full diagnostic
        try:
            print("\n" + "=" * 60)
            print("DIAGNOSTIC: Testing Jam MCP authentication flow")
            print("=" * 60)

            # Step 1: Initialize
            await debugger._initialize()

            # Step 2: Try without session (should fail)
            print("\n" + "-" * 60)
            print("Testing call WITHOUT session ID...")
            print("-" * 60)
            await debugger._call_tool_without_session("getJamDetails", {"jamId": jam_id})

            # Step 3: Try with session (should succeed)
            print("\n" + "-" * 60)
            print("Testing call WITH session ID...")
            print("-" * 60)
            await debugger._call_tool_with_session("getJamDetails", {"jamId": jam_id})

            # Print summary
            print("\n" + "=" * 60)
            print("SUMMARY")
            print("=" * 60)
            summary = debugger.get_summary()
            print(
                f"API Key present: {summary['api_key_present']} (length: {summary['api_key_length']})"
            )
            print(f"Session ID present: {summary['session_id_present']}")
            if summary["session_id"]:
                print(f"Session ID: {summary['session_id']}")

        except Exception as e:
            print(f"\nFAILED: {e}")
            raise

    asyncio.run(main())
