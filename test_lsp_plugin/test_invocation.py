#!/usr/bin/env python3
"""Test to inspect plugin loading and LSP tool availability."""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

from claude_agent_sdk import query, ClaudeAgentOptions


async def test_lsp_tool_invocation():
    """Try to invoke LSP tool directly."""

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

    # Create a Java file to analyze
    test_dir = Path(tempfile.mkdtemp(prefix="java_project_"))
    (test_dir / "Test.java").write_text("""
public class Test {
    public void hello() {
        System.out.println("Hello");
    }
}
""")

    print(f"Plugin dir: {plugin_dir}")
    print(f"Test dir: {test_dir}")

    # Prompt that specifically asks to use LSP tool
    prompt = """Please use the LSP tool to analyze the file Test.java. 
Use the LSP tool with operation 'documentSymbol' on Test.java.
If you don't have an LSP tool, tell me exactly: "I DO NOT HAVE AN LSP TOOL"
Do not use grep or other tools - only LSP if available."""

    print(f"\nPrompt: {prompt}")
    print("=" * 50)

    try:
        async for msg in query(
            prompt=prompt,
            options=ClaudeAgentOptions(
                cwd=str(test_dir),
                plugins=[{"type": "local", "path": str(plugin_dir)}],
                env={"ENABLE_LSP_TOOL": "1"},
                permission_mode="bypassPermissions",
                max_turns=2,
            ),
        ):
            msg_str = str(msg)

            # Check init message for tools
            if "SystemMessage" in str(type(msg)) and "init" in msg_str:
                import re

                tools_match = re.search(r"'tools': \[(.*?)\]", msg_str)
                if tools_match:
                    tools_str = tools_match.group(0)
                    print(f"\nTOOLS AVAILABLE: {tools_str}")
                    if "LSP" in tools_str:
                        print("*** LSP TOOL FOUND! ***")
                    else:
                        print("*** NO LSP TOOL IN LIST ***")

            # Check for tool use
            if "ToolUseBlock" in msg_str:
                print(f"\nTOOL USE: {msg_str[:500]}")
                if "lsp" in msg_str.lower():
                    print("*** LSP TOOL BEING USED! ***")

            # Check assistant response
            if "AssistantMessage" in str(type(msg)):
                if "DO NOT HAVE AN LSP TOOL" in msg_str:
                    print("\n*** ASSISTANT CONFIRMS NO LSP TOOL ***")
                elif "LSP" in msg_str:
                    print(f"\nASSISTANT RESPONSE (contains LSP): {msg_str[:500]}")

    except Exception as e:
        print(f"Error: {e}")
        import traceback

        traceback.print_exc()
    finally:
        import shutil

        shutil.rmtree(plugin_dir, ignore_errors=True)
        shutil.rmtree(test_dir, ignore_errors=True)


async def test_with_setting_sources():
    """Test with setting_sources to load user settings."""

    print("\n" + "=" * 50)
    print("TEST 2: With setting_sources=['user', 'project', 'local']")
    print("=" * 50)

    plugin_dir = Path(tempfile.mkdtemp(prefix="jdtls_plugin2_"))

    with open(plugin_dir / "plugin.json", "w") as f:
        json.dump({"name": "jdtls-test", "version": "0.1.0"}, f)

    with open(plugin_dir / ".lsp.json", "w") as f:
        json.dump(
            {
                "java": {
                    "command": "/opt/homebrew/bin/jdtls",
                    "args": [],
                    "extensionToLanguage": {".java": "java"},
                }
            },
            f,
        )

    try:
        async for msg in query(
            prompt="Do you have an LSP tool? Answer YES or NO only.",
            options=ClaudeAgentOptions(
                plugins=[{"type": "local", "path": str(plugin_dir)}],
                env={"ENABLE_LSP_TOOL": "1"},
                setting_sources=["user", "project", "local"],
                permission_mode="bypassPermissions",
                max_turns=1,
            ),
        ):
            msg_str = str(msg)
            if "'tools':" in msg_str:
                import re

                tools_match = re.search(r"'tools': \[(.*?)\]", msg_str)
                if tools_match:
                    print(f"TOOLS: {tools_match.group(0)[:300]}")
    finally:
        import shutil

        shutil.rmtree(plugin_dir, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(test_lsp_tool_invocation())
    asyncio.run(test_with_setting_sources())
