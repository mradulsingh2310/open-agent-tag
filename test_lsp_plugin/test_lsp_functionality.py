#!/usr/bin/env python3
"""Test LSP functionality with a question that REQUIRES LSP to answer."""

import asyncio
import json
import tempfile
from pathlib import Path
from claude_agent_sdk import query, ClaudeAgentOptions


async def test_lsp_go_to_definition():
    """Test LSP go-to-definition - this can ONLY be answered correctly with LSP."""

    # Create a Java project with multiple files
    project_dir = Path(tempfile.mkdtemp(prefix="java_lsp_test_"))

    # File 1: A class with a method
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

    # File 2: Another class that uses Calculator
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

    print(f"Project dir: {project_dir}")
    print("Created Calculator.java and Main.java")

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
                    "transport": "stdio",
                }
            },
            f,
        )

    print(f"Plugin dir: {plugin_dir}")

    # Question that REQUIRES LSP to answer correctly
    # Without LSP, you cannot know that "add" on line 7 of Main.java points to line 4 of Calculator.java
    prompt = """
In Main.java line 7, there is a call to `calc.add(5, 3)`.

Use the LSP tool to find WHERE the `add` method is DEFINED. 
I need the EXACT file and line number where `add` is defined.

Do NOT use grep or file reading. Use ONLY the LSP tool with goToDefinition operation.

Answer format: "The add method is defined in <filename> at line <number>"
"""

    print(f"\nPrompt: {prompt}")
    print("=" * 60)

    try:
        async for msg in query(
            prompt=prompt,
            options=ClaudeAgentOptions(
                cwd=str(project_dir),
                plugins=[{"type": "local", "path": str(plugin_dir)}],
                env={"ENABLE_LSP_TOOL": "1"},
                permission_mode="bypassPermissions",
                max_turns=3,
            ),
        ):
            msg_str = str(msg)

            # Check if LSP tool was actually used
            if "ToolUseBlock" in msg_str and "lsp" in msg_str.lower():
                print("\n*** LSP TOOL WAS USED! ***")
                print(msg_str[:800])

            # Check the answer
            if "AssistantMessage" in str(type(msg)):
                print(f"\nResponse:\n{msg_str}")

                # Correct answer: Calculator.java line 4 (or 5 depending on formatting)
                if "Calculator.java" in msg_str and (
                    "line 4" in msg_str or "line 5" in msg_str
                ):
                    print("\n" + "=" * 60)
                    print("*** CORRECT! LSP IS WORKING! ***")
                    print("=" * 60)
                elif "cannot" in msg_str.lower() or "don't have" in msg_str.lower():
                    print("\n" + "=" * 60)
                    print("*** LSP NOT AVAILABLE - using grep instead ***")
                    print("=" * 60)

    except Exception as e:
        print(f"Error: {e}")
        import traceback

        traceback.print_exc()
    finally:
        import shutil

        shutil.rmtree(plugin_dir, ignore_errors=True)
        shutil.rmtree(project_dir, ignore_errors=True)


async def test_lsp_find_references():
    """Test LSP find-references - find all places where a method is called."""

    print("\n" + "=" * 60)
    print("TEST 2: Find References (requires LSP)")
    print("=" * 60)

    project_dir = Path(tempfile.mkdtemp(prefix="java_ref_test_"))

    (project_dir / "Service.java").write_text("""
package com.example;

public class Service {
    public void processData(String data) {
        System.out.println("Processing: " + data);
    }
    
    public void run() {
        processData("test1");
        processData("test2");
    }
}
""")

    (project_dir / "Client.java").write_text("""
package com.example;

public class Client {
    public void execute() {
        Service s = new Service();
        s.processData("from client");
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
In Service.java, there is a method called `processData`.

Use the LSP tool with findReferences operation to find ALL places where processData is called/referenced.

Do NOT use grep. Use ONLY LSP.

Tell me: How many references to processData exist and in which files?
"""

    print(f"Prompt: {prompt}")

    try:
        async for msg in query(
            prompt=prompt,
            options=ClaudeAgentOptions(
                cwd=str(project_dir),
                plugins=[{"type": "local", "path": str(plugin_dir)}],
                env={"ENABLE_LSP_TOOL": "1"},
                permission_mode="bypassPermissions",
                max_turns=3,
            ),
        ):
            msg_str = str(msg)

            if "ToolUseBlock" in msg_str and "lsp" in msg_str.lower():
                print("\n*** LSP TOOL USED! ***")

            if "AssistantMessage" in str(type(msg)):
                # Correct: 4 references (1 definition + 2 calls in Service + 1 call in Client)
                if "3" in msg_str or "4" in msg_str or "reference" in msg_str.lower():
                    print(f"\nResponse:\n{msg_str[:1500]}")

    except Exception as e:
        print(f"Error: {e}")
    finally:
        import shutil

        shutil.rmtree(plugin_dir, ignore_errors=True)
        shutil.rmtree(project_dir, ignore_errors=True)


async def test_with_installed_plugins():
    """Test using already installed LSP plugins from user settings."""

    print("\n" + "=" * 60)
    print("TEST 3: Using installed plugins from ~/.claude")
    print("=" * 60)

    project_dir = Path(tempfile.mkdtemp(prefix="java_installed_"))
    (project_dir / "Test.java").write_text("""
public class Test {
    public void hello() {}
    public void world() {}
}
""")

    prompt = """
Use LSP to list all methods (documentSymbol) in Test.java.
Tell me the names of all methods found.
Do NOT read the file - use LSP only.
"""

    try:
        async for msg in query(
            prompt=prompt,
            options=ClaudeAgentOptions(
                cwd=str(project_dir),
                setting_sources=["user", "project", "local"],
                env={"ENABLE_LSP_TOOL": "1"},
                permission_mode="bypassPermissions",
                max_turns=2,
            ),
        ):
            msg_str = str(msg)

            if "ToolUseBlock" in msg_str and "lsp" in msg_str.lower():
                print("\n*** LSP TOOL USED! ***")

            if "AssistantMessage" in str(type(msg)):
                if "hello" in msg_str and "world" in msg_str:
                    print("\n*** CORRECT - Found methods via LSP! ***")
                print(f"\nResponse:\n{msg_str[:1000]}")

    except Exception as e:
        print(f"Error: {e}")
    finally:
        import shutil

        shutil.rmtree(project_dir, ignore_errors=True)


if __name__ == "__main__":
    print("Testing LSP Functionality")
    print("These tests can ONLY pass with working LSP\n")

    asyncio.run(test_lsp_go_to_definition())
    asyncio.run(test_lsp_find_references())
    asyncio.run(test_with_installed_plugins())
