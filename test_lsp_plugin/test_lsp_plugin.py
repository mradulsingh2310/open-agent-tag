#!/usr/bin/env python3
"""Test script to verify LSP plugin works with Claude Agent SDK."""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

# Add strike to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient


async def test_lsp_plugin():
    """Test if LSP tool is available when using a plugin."""

    # Create a temporary plugin directory
    plugin_dir = Path(tempfile.mkdtemp(prefix="jdtls_plugin_"))

    # Create plugin.json
    plugin_json = {
        "name": "jdtls-test",
        "version": "0.1.0",
        "description": "Test JDTLS plugin for LSP",
        "author": {"name": "Test"},
    }
    with open(plugin_dir / "plugin.json", "w") as f:
        json.dump(plugin_json, f, indent=2)

    # Create .lsp.json - configure jdtls
    # Use the homebrew jdtls path
    lsp_json = {
        "java": {
            "command": "/opt/homebrew/bin/jdtls",
            "args": [],
            "extensionToLanguage": {".java": "java"},
            "transport": "stdio",
            "initializationOptions": {},
            "settings": {},
            "maxRestarts": 3,
        }
    }
    with open(plugin_dir / ".lsp.json", "w") as f:
        json.dump(lsp_json, f, indent=2)

    print(f"Created plugin at: {plugin_dir}")
    print(f"plugin.json: {plugin_json}")
    print(f".lsp.json: {lsp_json}")

    # Create a test Java file
    test_dir = Path(tempfile.mkdtemp(prefix="java_test_"))
    java_file = test_dir / "Test.java"
    java_file.write_text("""
public class Test {
    public static void main(String[] args) {
        System.out.println("Hello");
    }
}
""")
    print(f"\nCreated test Java file at: {java_file}")

    # Build options with plugin
    options = ClaudeAgentOptions(
        cwd=str(test_dir),
        plugins=[{"type": "local", "path": str(plugin_dir)}],
        env={"ENABLE_LSP_TOOL": "1"},
        permission_mode="bypassPermissions",
        allowed_tools=["Read", "Bash", "LSP"],  # Try to allow LSP explicitly
    )

    print(f"\nOptions: plugins={options.plugins}, env={options.env}")

    # Connect and test
    print("\n" + "=" * 60)
    print("Connecting to Claude with LSP plugin...")
    print("=" * 60)

    client = ClaudeSDKClient(options=options)

    try:
        await client.connect(
            "List the available tools you have access to. Do you have an LSP tool?"
        )

        print("\nReceiving messages...")
        async for msg in client.receive_messages():
            print(f"\nMessage type: {type(msg).__name__}")
            if hasattr(msg, "content"):
                for block in msg.content:
                    if hasattr(block, "text"):
                        print(f"Text: {block.text[:500]}...")
                    else:
                        print(f"Block: {type(block).__name__}")
            elif hasattr(msg, "result"):
                print(f"Result: {msg.result}")

            # Check if LSP tool was mentioned
            if hasattr(msg, "content"):
                for block in msg.content:
                    if hasattr(block, "text") and "LSP" in block.text.upper():
                        print("\n" + "!" * 60)
                        print("LSP MENTIONED IN RESPONSE!")
                        print("!" * 60)

    except Exception as e:
        print(f"\nError: {type(e).__name__}: {e}")
        import traceback

        traceback.print_exc()
    finally:
        # Cleanup
        import shutil

        shutil.rmtree(plugin_dir, ignore_errors=True)
        shutil.rmtree(test_dir, ignore_errors=True)
        print("\nCleaned up temp directories")


async def test_lsp_tool_directly():
    """Test if LSP tool can be invoked directly."""

    print("\n" + "=" * 60)
    print("TEST 2: Trying to invoke LSP tool directly")
    print("=" * 60)

    # Create plugin
    plugin_dir = Path(tempfile.mkdtemp(prefix="jdtls_plugin2_"))

    plugin_json = {"name": "jdtls-test", "version": "0.1.0"}
    with open(plugin_dir / "plugin.json", "w") as f:
        json.dump(plugin_json, f)

    lsp_json = {
        "java": {
            "command": "/opt/homebrew/bin/jdtls",
            "args": [],
            "extensionToLanguage": {".java": "java"},
            "transport": "stdio",
        }
    }
    with open(plugin_dir / ".lsp.json", "w") as f:
        json.dump(lsp_json, f)

    # Create test Java file with a method
    test_dir = Path(tempfile.mkdtemp(prefix="java_test2_"))
    java_file = test_dir / "Calculator.java"
    java_file.write_text("""
public class Calculator {
    public int add(int a, int b) {
        return a + b;
    }
    
    public int subtract(int a, int b) {
        return a - b;
    }
}
""")

    options = ClaudeAgentOptions(
        cwd=str(test_dir),
        plugins=[{"type": "local", "path": str(plugin_dir)}],
        env={"ENABLE_LSP_TOOL": "1"},
        permission_mode="bypassPermissions",
    )

    client = ClaudeSDKClient(options=options)

    try:
        # Ask to use LSP tool
        prompt = """
If you have access to an LSP tool, please use it to:
1. Go to the definition of the 'add' method in Calculator.java
2. Find references to 'subtract' method

If you don't have an LSP tool, tell me what tools you do have.
"""
        await client.connect(prompt)

        async for msg in client.receive_messages():
            if hasattr(msg, "content"):
                for block in msg.content:
                    if hasattr(block, "text"):
                        print(f"\n{block.text}")

    except Exception as e:
        print(f"\nError: {e}")
        import traceback

        traceback.print_exc()
    finally:
        import shutil

        shutil.rmtree(plugin_dir, ignore_errors=True)
        shutil.rmtree(test_dir, ignore_errors=True)


async def main():
    print("Testing LSP Plugin with Claude Agent SDK")
    print("=" * 60)

    # Check if bundled CLI exists
    sdk_path = (
        Path(__file__).parent.parent
        / ".venv"
        / "lib"
        / "python3.13"
        / "site-packages"
        / "claude_agent_sdk"
        / "_bundled"
        / "claude"
    )
    if sdk_path.exists():
        print(f"Using bundled CLI: {sdk_path}")
    else:
        print("Bundled CLI not found, will use system claude")

    # Check jdtls
    print(f"jdtls location: /opt/homebrew/bin/jdtls")

    await test_lsp_plugin()
    print("\n\n")
    await test_lsp_tool_directly()


if __name__ == "__main__":
    asyncio.run(main())
