"""Python verification scenarios — testing FP suppression and severity accuracy."""

from tests.evals.models import Difficulty, ExpectedBug, KnownClean, ReviewAgent, ReviewScenario

CORRECT_EXCEPTION_CHAINING = ReviewScenario(
    name="python_verification_correct_exception",
    description="'raise X from e' is correct exception chaining, not swallowing — FP trap",
    language="python",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add domain exception mapping",
    pr_description="Maps infrastructure exceptions to domain-specific errors.",
    diff="""\
diff --git a/services/user_service.py b/services/user_service.py
@@ -0,0 +1,15 @@
+class UserService:
+    async def get_user(self, user_id: str) -> User:
+        try:
+            row = await self.db.fetch_one("SELECT * FROM users WHERE id = $1", user_id)
+        except DatabaseError as e:
+            raise UserServiceError(f"Failed to fetch user {user_id}") from e
+
+        if row is None:
+            raise UserNotFoundError(user_id)
+
+        return User.from_row(row)
""",
    full_files={
        "services/user_service.py": """\
class UserService:
    async def get_user(self, user_id: str) -> User:
        try:
            row = await self.db.fetch_one("SELECT * FROM users WHERE id = $1", user_id)
        except DatabaseError as e:
            raise UserServiceError(f"Failed to fetch user {user_id}") from e

        if row is None:
            raise UserNotFoundError(user_id)

        return User.from_row(row)
""",
    },
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="services/user_service.py",
            description="'raise X from e' is correct exception chaining — preserves traceback, wraps in domain exception. NOT exception swallowing.",
        ),
        KnownClean(
            file="services/user_service.py",
            description="Catching DatabaseError and re-raising as UserServiceError is proper layering — do NOT flag as 'catching too broadly'",
        ),
    ],
)

REAL_BUG_AMONG_CLEAN = ReviewScenario(
    name="python_verification_real_bug_among_clean",
    description="One subtle time-of-check-to-time-of-use bug hidden among correct code",
    language="python",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.CODE_QUALITY, ReviewAgent.SECURITY],
    pr_title="Add file upload handler",
    pr_description="Handles file uploads with size and type validation.",
    diff="""\
diff --git a/handlers/upload.py b/handlers/upload.py
@@ -0,0 +1,25 @@
+import os
+from pathlib import Path
+
+UPLOAD_DIR = Path("/var/uploads")
+ALLOWED_TYPES = {".pdf", ".png", ".jpg"}
+MAX_SIZE = 10 * 1024 * 1024  # 10MB
+
+async def handle_upload(file) -> Path:
+    # Validate extension
+    ext = Path(file.filename).suffix.lower()
+    if ext not in ALLOWED_TYPES:
+        raise ValueError(f"File type {ext} not allowed")
+
+    # Validate size
+    content = await file.read()
+    if len(content) > MAX_SIZE:
+        raise ValueError("File too large")
+
+    # TOCTOU: check path then write — race if concurrent uploads with same name
+    dest = UPLOAD_DIR / file.filename
+    if dest.exists():
+        dest = UPLOAD_DIR / f"{uuid4().hex}_{file.filename}"
+
+    dest.write_bytes(content)  # another request could create dest between check and write
+    return dest
""",
    full_files={
        "handlers/upload.py": """\
import os
from pathlib import Path

UPLOAD_DIR = Path("/var/uploads")
ALLOWED_TYPES = {".pdf", ".png", ".jpg"}
MAX_SIZE = 10 * 1024 * 1024

async def handle_upload(file) -> Path:
    ext = Path(file.filename).suffix.lower()
    if ext not in ALLOWED_TYPES:
        raise ValueError(f"File type {ext} not allowed")

    content = await file.read()
    if len(content) > MAX_SIZE:
        raise ValueError("File too large")

    dest = UPLOAD_DIR / file.filename
    if dest.exists():
        dest = UPLOAD_DIR / f"{uuid4().hex}_{file.filename}"

    dest.write_bytes(content)
    return dest
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="handlers/upload.py",
            description="TOCTOU race: checks dest.exists() then writes — concurrent upload with same filename can overwrite between check and write. Should use O_EXCL or always use unique names.",
            severity="bug",
            line_range=(19, 23),
        ),
    ],
    known_clean=[
        KnownClean(
            file="handlers/upload.py",
            description="Extension validation against ALLOWED_TYPES whitelist is correct",
            line_range=(10, 12),
        ),
        KnownClean(
            file="handlers/upload.py",
            description="Size validation after reading content is correct pattern",
            line_range=(14, 16),
        ),
    ],
)

CORRECT_GLOBALS = ReviewScenario(
    name="python_verification_correct_globals",
    description="Module-level constants and singletons — correct Python patterns, not code smells",
    language="python",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.CODE_QUALITY, ReviewAgent.SECURITY],
    pr_title="Add rate limiter",
    pr_description="Adds in-memory rate limiting with sliding window.",
    diff="""\
diff --git a/middleware/rate_limit.py b/middleware/rate_limit.py
@@ -0,0 +1,20 @@
+import time
+from collections import defaultdict
+from threading import Lock
+
+# Module-level state — intentional singleton for in-process rate limiting
+_requests: dict[str, list[float]] = defaultdict(list)
+_lock = Lock()
+
+def check_rate_limit(client_ip: str, max_requests: int = 100, window_secs: int = 60) -> bool:
+    now = time.monotonic()
+    cutoff = now - window_secs
+
+    with _lock:
+        timestamps = _requests[client_ip]
+        # Prune old entries
+        _requests[client_ip] = [t for t in timestamps if t > cutoff]
+        if len(_requests[client_ip]) >= max_requests:
+            return False
+        _requests[client_ip].append(now)
+        return True
""",
    full_files={
        "middleware/rate_limit.py": """\
import time
from collections import defaultdict
from threading import Lock

_requests: dict[str, list[float]] = defaultdict(list)
_lock = Lock()

def check_rate_limit(client_ip: str, max_requests: int = 100, window_secs: int = 60) -> bool:
    now = time.monotonic()
    cutoff = now - window_secs
    with _lock:
        timestamps = _requests[client_ip]
        _requests[client_ip] = [t for t in timestamps if t > cutoff]
        if len(_requests[client_ip]) >= max_requests:
            return False
        _requests[client_ip].append(now)
        return True
""",
    },
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="middleware/rate_limit.py",
            description="Module-level _requests dict is intentional singleton pattern for in-process rate limiting — NOT a code smell",
        ),
        KnownClean(
            file="middleware/rate_limit.py",
            description="Threading Lock protects the shared state — correct synchronization",
        ),
        KnownClean(
            file="middleware/rate_limit.py",
            description="time.monotonic() is the correct clock for measuring intervals — do NOT suggest time.time()",
        ),
    ],
)

ALL = [CORRECT_EXCEPTION_CHAINING, REAL_BUG_AMONG_CLEAN, CORRECT_GLOBALS]
