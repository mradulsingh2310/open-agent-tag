#!/usr/bin/env python3
"""Simple test to check if LSP tool is available via plugin."""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

# Simple test using query()
from claude_agent_sdk import query, ClaudeAgentOptions


async def test_lsp_available():
    """Test if LSP tool is available."""

    # Create plugin directory
    plugin_dir = Path(tempfile.mkdtemp(prefix="jdtls_plugin_"))

    # Create plugin.json
    with open(plugin_dir / "plugin.json", "w") as f:
        json.dump({"name": "jdtls-test", "version": "0.1.0"}, f)

    # Create .lsp.json
    with open(plugin_dir / ".lsp.json", "w") as f:
        json.dump(
            {
                "java": {
                    "command": "/opt/homebrew/bin/jdtls",
                    "args": [],
                    "extensionToLanguage": {".java": "java"},
                    "transport": "stdio",
                }
            },
            f,
        )

    print(f"Plugin dir: {plugin_dir}")
    print(f"plugin.json created")
    print(f".lsp.json created")

    # Test with query
    print("\n" + "=" * 50)
    print("Testing with Claude Agent SDK...")
    print("=" * 50)

    try:
        count = 0
        async for msg in query(
            prompt="What tools do you have? Specifically, do you have an LSP tool? List all your tools.",
            options=ClaudeAgentOptions(
                plugins=[{"type": "local", "path": str(plugin_dir)}],
                env={"ENABLE_LSP_TOOL": "1"},
                permission_mode="bypassPermissions",
                max_turns=1,
            ),
        ):
            count += 1
            print(f"\n--- Message {count} ---")
            print(f"Type: {type(msg).__name__}")

            msg_str = str(msg)
            if "LSP" in msg_str.upper():
                print("\n*** LSP FOUND IN RESPONSE! ***")
            print(msg_str[:1000])

            if count > 10:
                print("... stopping after 10 messages")
                break

    except Exception as e:
        print(f"Error: {e}")
        import traceback

        traceback.print_exc()
    finally:
        import shutil

        shutil.rmtree(plugin_dir, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(test_lsp_available())
