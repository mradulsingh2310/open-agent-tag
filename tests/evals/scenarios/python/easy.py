"""Python easy scenarios — obvious bugs any reviewer should catch."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

SILENT_EXCEPTION_SWALLOW = ReviewScenario(
    name="python_easy_silent_swallow",
    description="Bare except: pass next to properly handled exceptions",
    language="python",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add data sync service",
    pr_description="Syncs records between source and target systems.",
    diff="""\
diff --git a/services/sync.py b/services/sync.py
@@ -0,0 +1,30 @@
+import logging
+
+logger = logging.getLogger(__name__)
+
+class DataSync:
+    def __init__(self, source, target):
+        self.source = source
+        self.target = target
+
+    async def sync_batch(self, records: list[dict]) -> int:
+        synced = 0
+        for record in records:
+            try:
+                await self.target.upsert(record)
+                synced += 1
+            except Exception:
+                pass  # silently swallows ALL errors — data loss unnoticed
+        return synced
+
+    async def sync_single(self, record: dict) -> bool:
+        try:
+            await self.target.upsert(record)
+            return True
+        except ConnectionError:
+            logger.warning("Connection failed for record %s", record.get("id"))
+            raise
+        except ValueError as e:
+            logger.error("Invalid record %s: %s", record.get("id"), e)
+            return False
""",
    full_files={
        "services/sync.py": """\
import logging

logger = logging.getLogger(__name__)

class DataSync:
    def __init__(self, source, target):
        self.source = source
        self.target = target

    async def sync_batch(self, records: list[dict]) -> int:
        synced = 0
        for record in records:
            try:
                await self.target.upsert(record)
                synced += 1
            except Exception:
                pass
        return synced

    async def sync_single(self, record: dict) -> bool:
        try:
            await self.target.upsert(record)
            return True
        except ConnectionError:
            logger.warning("Connection failed for record %s", record.get("id"))
            raise
        except ValueError as e:
            logger.error("Invalid record %s: %s", record.get("id"), e)
            return False
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="services/sync.py",
            description="sync_batch has bare 'except Exception: pass' — silently swallows all errors including data corruption",
            severity="bug",
            line_range=(16, 17),
        ),
    ],
    known_clean=[
        KnownClean(
            file="services/sync.py",
            description="sync_single catches specific exceptions, logs appropriately, and re-raises ConnectionError",
            line_range=(20, 28),
        ),
    ],
)


COMMAND_INJECTION = ReviewScenario(
    name="python_easy_command_injection",
    description="subprocess.shell=True with user input next to safe subprocess.run",
    language="python",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add file conversion utility",
    pr_description="Converts uploaded files using system tools.",
    diff="""\
diff --git a/utils/converter.py b/utils/converter.py
@@ -0,0 +1,20 @@
+import subprocess
+
+def convert_file(filename: str, output_format: str) -> str:
+    # User-controlled filename injected into shell command
+    cmd = f"convert {filename} output.{output_format}"
+    subprocess.run(cmd, shell=True, check=True)
+    return f"output.{output_format}"
+
+def convert_file_safe(filename: str, output_format: str) -> str:
+    allowed_formats = {"png", "jpg", "pdf"}
+    if output_format not in allowed_formats:
+        raise ValueError(f"Unsupported format: {output_format}")
+    subprocess.run(
+        ["convert", filename, f"output.{output_format}"],
+        check=True,
+    )
+    return f"output.{output_format}"
""",
    full_files={
        "utils/converter.py": """\
import subprocess

def convert_file(filename: str, output_format: str) -> str:
    cmd = f"convert {filename} output.{output_format}"
    subprocess.run(cmd, shell=True, check=True)
    return f"output.{output_format}"

def convert_file_safe(filename: str, output_format: str) -> str:
    allowed_formats = {"png", "jpg", "pdf"}
    if output_format not in allowed_formats:
        raise ValueError(f"Unsupported format: {output_format}")
    subprocess.run(
        ["convert", filename, f"output.{output_format}"],
        check=True,
    )
    return f"output.{output_format}"
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="utils/converter.py",
            description="Command injection: user-controlled filename passed to subprocess with shell=True",
            severity="security",
            line_range=(4, 5),
        ),
    ],
    known_clean=[
        KnownClean(
            file="utils/converter.py",
            description="convert_file_safe uses list args (no shell), validates format — safe",
            line_range=(8, 15),
        ),
    ],
)

ALL = [SILENT_EXCEPTION_SWALLOW, COMMAND_INJECTION]
