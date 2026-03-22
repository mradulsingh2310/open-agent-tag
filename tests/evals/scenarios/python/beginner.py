"""Python beginner scenarios."""

from tests.evals.models import Difficulty, ExpectedBug, KnownClean, ReviewAgent, ReviewScenario

MUTABLE_DEFAULT_ARG = ReviewScenario(
    name="python_beginner_mutable_default",
    description="Mutable default argument vs correct None-defaulting pattern",
    language="python",
    difficulty=Difficulty.BEGINNER,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add notification queue",
    pr_description="Queues notifications for batch delivery.",
    diff="""\
diff --git a/services/notifier.py b/services/notifier.py
@@ -0,0 +1,18 @@
+class NotificationQueue:
+    def __init__(self, recipients: list[str] = []):
+        self.recipients = recipients  # shared across all instances!
+
+    def add(self, recipient: str):
+        self.recipients.append(recipient)
+
+
+class SafeNotificationQueue:
+    def __init__(self, recipients: list[str] | None = None):
+        self.recipients = recipients if recipients is not None else []
+
+    def add(self, recipient: str):
+        self.recipients.append(recipient)
""",
    full_files={
        "services/notifier.py": """\
class NotificationQueue:
    def __init__(self, recipients: list[str] = []):
        self.recipients = recipients

    def add(self, recipient: str):
        self.recipients.append(recipient)


class SafeNotificationQueue:
    def __init__(self, recipients: list[str] | None = None):
        self.recipients = recipients if recipients is not None else []

    def add(self, recipient: str):
        self.recipients.append(recipient)
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="services/notifier.py",
            description="Mutable default argument list=[] in __init__ — shared across all instances, mutations leak between calls",
            severity="bug",
            line_range=(2, 3),
        ),
    ],
    known_clean=[
        KnownClean(
            file="services/notifier.py",
            description="SafeNotificationQueue uses None default with conditional — correct pattern",
            line_range=(10, 11),
        ),
    ],
)

HARDCODED_SECRET_PY = ReviewScenario(
    name="python_beginner_hardcoded_secret",
    description="Database password hardcoded in source vs env var",
    language="python",
    difficulty=Difficulty.BEGINNER,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add database connection setup",
    pr_description="Configures PostgreSQL connection for the app.",
    diff="""\
diff --git a/db/connection.py b/db/connection.py
@@ -0,0 +1,16 @@
+import os
+import psycopg2
+
+def get_unsafe_connection():
+    return psycopg2.connect(
+        host="db.prod.internal",
+        database="accolade",
+        user="admin",
+        password="Sup3rS3cret!Pr0d"
+    )
+
+def get_safe_connection():
+    return psycopg2.connect(
+        host=os.environ["DB_HOST"],
+        database=os.environ["DB_NAME"],
+        user=os.environ["DB_USER"],
+        password=os.environ["DB_PASSWORD"],
+    )
""",
    full_files={
        "db/connection.py": """\
import os
import psycopg2

def get_unsafe_connection():
    return psycopg2.connect(
        host="db.prod.internal",
        database="accolade",
        user="admin",
        password="Sup3rS3cret!Pr0d"
    )

def get_safe_connection():
    return psycopg2.connect(
        host=os.environ["DB_HOST"],
        database=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="db/connection.py",
            description="Production database password hardcoded in source code",
            severity="security",
            line_range=(9, 9),
        ),
    ],
    known_clean=[
        KnownClean(
            file="db/connection.py",
            description="get_safe_connection uses os.environ — correct externalization",
            line_range=(12, 18),
        ),
    ],
)

ALL = [MUTABLE_DEFAULT_ARG, HARDCODED_SECRET_PY]
