"""Python scenarios targeting the context-reviewer agent."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

UNRELATED_CHANGES = ReviewScenario(
    name="python_context_unrelated_changes",
    description="PR titled 'fix logging' but also reformats unrelated files",
    language="python",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Fix structured logging format",
    pr_description="Fixes JSON log output to include trace_id field.",
    diff="""\
diff --git a/services/logger.py b/services/logger.py
@@ -8,2 +8,3 @@
     def format(self, record):
-        return json.dumps({"msg": record.getMessage(), "level": record.levelname})
+        return json.dumps({"msg": record.getMessage(), "level": record.levelname,
+                           "trace_id": getattr(record, "trace_id", None)})

diff --git a/utils/helpers.py b/utils/helpers.py
@@ -1,5 +1,5 @@
-def   parse_int(val):
-    return  int(val)
+def parse_int(val):
+    return int(val)

diff --git a/models/user.py b/models/user.py
@@ -3,3 +3,3 @@
-class  User:
-    name:str
+class User:
+    name: str
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="utils/helpers.py",
            description="Scope creep: whitespace reformatting in helpers.py and models/user.py is unrelated to the logging fix",
            severity="suggestion",
        ),
    ],
    known_clean=[
        KnownClean(
            file="services/logger.py",
            description="The logger.py change is the actual fix — adding trace_id to JSON output, matches PR description",
        ),
    ],
)


MISSING_MIGRATION = ReviewScenario(
    name="python_context_missing_migration",
    description="New model field added but no Alembic migration in the PR",
    language="python",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Add phone number to user profile",
    pr_description="Adds optional phone_number field to the User model.",
    diff="""\
diff --git a/models/user.py b/models/user.py
@@ -8,0 +9,1 @@
+    phone_number: str | None = Column(String(20), nullable=True)

diff --git a/schemas/user.py b/schemas/user.py
@@ -5,0 +6,1 @@
+    phone_number: str | None = None

diff --git a/routes/users.py b/routes/users.py
@@ -15,0 +16,1 @@
+        phone_number=req.phone_number,
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="models/user.py",
            description="New database column added to User model but no Alembic migration file included in this PR — the column won't exist in the database",
            severity="warning",
        ),
    ],
    known_clean=[
        KnownClean(
            file="schemas/user.py",
            description="Adding phone_number to the Pydantic schema is correct and matches the model change",
        ),
    ],
)

ALL = [UNRELATED_CHANGES, MISSING_MIGRATION]
