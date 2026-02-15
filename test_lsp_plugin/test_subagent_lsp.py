#!/usr/bin/env python3
"""Test to confirm LSP is available via subagent (Task tool)."""

import asyncio
import json
import tempfile
from pathlib import Path
from claude_agent_sdk import query, ClaudeAgentOptions


async def test_lsp_via_subagent():
    """Confirm LSP works via subagent (Task tool)."""

    # Create a Java project
    project_dir = Path(tempfile.mkdtemp(prefix="java_subagent_"))

    (project_dir / "Calculator.java").write_text("""
package com.example;

public class Calculator {
    public int add(int a, int b) {
        return a + b;
    }
    
    public int multiply(int a, int b) {
        return a * b;
    }
}
""")

    (project_dir / "Main.java").write_text("""
package com.example;

public class Main {
    public static void main(String[] args) {
        Calculator calc = new Calculator();
        int result = calc.add(5, 3);
        System.out.println(result);
    }
}
""")

    # Create plugin
    plugin_dir = Path(tempfile.mkdtemp(prefix="jdtls_plugin_"))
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

    print(f"Project: {project_dir}")
    print(f"Plugin: {plugin_dir}")
    print("\n" + "=" * 60)
    print("Testing LSP via Task subagent...")
    print("=" * 60)

    # Direct the agent to use Task with LSP
    prompt = """
I need you to find where the `add` method is defined when called from Main.java line 7.

Use the Task tool to spawn a subagent with this exact prompt:
---
Use the LSP tool with operation 'goToDefinition' on file Main.java at line 7, character 25 
(where calc.add is called). Report the exact file and line where add is defined.

Do NOT use grep or Read. Use ONLY the LSP tool.
---

Wait for the subagent result and report it.
"""

    lsp_used = False
    lsp_result = None

    try:
        async for msg in query(
            prompt=prompt,
            options=ClaudeAgentOptions(
                cwd=str(project_dir),
                plugins=[{"type": "local", "path": str(plugin_dir)}],
                env={"ENABLE_LSP_TOOL": "1"},
                permission_mode="bypassPermissions",
                max_turns=5,
            ),
        ):
            msg_str = str(msg)

            # Detect LSP tool use
            if "'name': 'LSP'" in msg_str or '"name": "LSP"' in msg_str:
                lsp_used = True
                print("\n*** LSP TOOL DETECTED! ***")
                # Extract the input
                if "findReferences" in msg_str:
                    print("Operation: findReferences")
                if "goToDefinition" in msg_str:
                    print("Operation: goToDefinition")
                print(msg_str[:600])

            # Check for ToolResult with LSP output
            if "ToolResult" in msg_str or "tool_result" in msg_str.lower():
                print(f"\nTool Result:\n{msg_str[:800]}")
                if "Calculator.java" in msg_str:
                    lsp_result = "FOUND in Calculator.java"

            # Final answer
            if "ResultMessage" in str(type(msg)):
                print(f"\nFinal Result:\n{msg_str[:1000]}")

    except Exception as e:
        print(f"Error: {e}")
        import traceback

        traceback.print_exc()
    finally:
        import shutil

        shutil.rmtree(plugin_dir, ignore_errors=True)
        shutil.rmtree(project_dir, ignore_errors=True)

    print("\n" + "=" * 60)
    if lsp_used:
        print("SUCCESS: LSP tool was used!")
        if lsp_result:
            print(f"RESULT: {lsp_result}")
    else:
        print("FAILED: LSP tool was not used")
    print("=" * 60)


async def test_lsp_find_references_directly():
    """Have the agent directly use LSP via Task."""

    print("\n" + "=" * 60)
    print("TEST: LSP findReferences via Task")
    print("=" * 60)

    project_dir = Path(tempfile.mkdtemp(prefix="java_refs_"))

    (project_dir / "Service.java").write_text("""
public class Service {
    public void processData(String data) {
        System.out.println(data);
    }
    
    public void run() {
        processData("test1");
    }
}
""")

    (project_dir / "Client.java").write_text("""
public class Client {
    public void exec() {
        new Service().processData("client");
    }
}
""")

    plugin_dir = Path(tempfile.mkdtemp(prefix="jdtls_plugin_"))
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

    prompt = """
Use the Task tool to spawn a general-purpose agent with this prompt:
---
In Service.java at line 3, there is a method called `processData`.
Use the LSP tool with operation 'findReferences' to find ALL references to this method.
Return the list of files and line numbers where processData is referenced.
---

Wait for the result and tell me how many references were found.
"""

    try:
        async for msg in query(
            prompt=prompt,
            options=ClaudeAgentOptions(
                cwd=str(project_dir),
                plugins=[{"type": "local", "path": str(plugin_dir)}],
                env={"ENABLE_LSP_TOOL": "1"},
                permission_mode="bypassPermissions",
                max_turns=5,
            ),
        ):
            msg_str = str(msg)

            if "'name': 'LSP'" in msg_str:
                print(f"\n*** LSP TOOL: {msg_str[:500]}")

            if "ToolResult" in msg_str or "references" in msg_str.lower():
                if "Service.java" in msg_str or "Client.java" in msg_str:
                    print(f"\n*** FOUND REFERENCES: {msg_str[:600]}")

    except Exception as e:
        print(f"Error: {e}")
    finally:
        import shutil

        shutil.rmtree(plugin_dir, ignore_errors=True)
        shutil.rmtree(project_dir, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(test_lsp_via_subagent())
    asyncio.run(test_lsp_find_references_directly())
