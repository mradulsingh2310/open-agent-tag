"""Python medium scenarios — async pitfalls, auth logic errors."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

ASYNC_CONTEXT_LEAK = ReviewScenario(
    name="python_medium_async_context_leak",
    description="aiohttp session created but never closed next to proper async context manager",
    language="python",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add external API client",
    pr_description="HTTP client for calling external weather API.",
    diff="""\
diff --git a/clients/weather.py b/clients/weather.py
@@ -0,0 +1,28 @@
+import aiohttp
+
+class WeatherClient:
+    def __init__(self, base_url: str):
+        self.base_url = base_url
+        self.session = aiohttp.ClientSession()  # created but never closed
+
+    async def get_forecast(self, city: str) -> dict:
+        async with self.session.get(f"{self.base_url}/forecast/{city}") as resp:
+            return await resp.json()
+
+
+class WeatherClientSafe:
+    def __init__(self, base_url: str):
+        self.base_url = base_url
+        self._session: aiohttp.ClientSession | None = None
+
+    async def _get_session(self) -> aiohttp.ClientSession:
+        if self._session is None or self._session.closed:
+            self._session = aiohttp.ClientSession()
+        return self._session
+
+    async def get_forecast(self, city: str) -> dict:
+        session = await self._get_session()
+        async with session.get(f"{self.base_url}/forecast/{city}") as resp:
+            return await resp.json()
+
+    async def close(self):
+        if self._session and not self._session.closed:
+            await self._session.close()
""",
    full_files={
        "clients/weather.py": """\
import aiohttp

class WeatherClient:
    def __init__(self, base_url: str):
        self.base_url = base_url
        self.session = aiohttp.ClientSession()

    async def get_forecast(self, city: str) -> dict:
        async with self.session.get(f"{self.base_url}/forecast/{city}") as resp:
            return await resp.json()


class WeatherClientSafe:
    def __init__(self, base_url: str):
        self.base_url = base_url
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def get_forecast(self, city: str) -> dict:
        session = await self._get_session()
        async with session.get(f"{self.base_url}/forecast/{city}") as resp:
            return await resp.json()

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="clients/weather.py",
            description="WeatherClient creates aiohttp.ClientSession in __init__ but never closes it — resource leak, unclosed connector warnings",
            severity="warning",
            line_range=(5, 6),
        ),
    ],
    known_clean=[
        KnownClean(
            file="clients/weather.py",
            description="WeatherClientSafe has lazy session creation and explicit close() method — correct pattern",
            line_range=(13, 30),
        ),
    ],
)


BROKEN_AUTH_CHECK = ReviewScenario(
    name="python_medium_broken_auth",
    description="Authorization check uses OR instead of AND — permits unintended access",
    language="python",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.SECURITY, ReviewAgent.CODE_QUALITY],
    pr_title="Add permission checks to admin endpoints",
    pr_description="Ensures only admins or resource owners can modify resources.",
    diff="""\
diff --git a/middleware/auth.py b/middleware/auth.py
@@ -0,0 +1,22 @@
+def check_permission(user, resource) -> bool:
+    \"\"\"Check if user can modify a resource.
+    Should be: user is admin AND owns the resource, OR user is superadmin.
+    \"\"\"
+    # BUG: OR instead of AND — any admin OR any resource owner can modify
+    if user.is_admin or resource.owner_id == user.id:
+        return True
+    if user.is_superadmin:
+        return True
+    return False
+
+
+def check_permission_correct(user, resource) -> bool:
+    \"\"\"Correctly checks: admin who owns the resource, or superadmin.\"\"\"
+    if user.is_superadmin:
+        return True
+    if user.is_admin and resource.owner_id == user.id:
+        return True
+    return False
""",
    full_files={
        "middleware/auth.py": """\
def check_permission(user, resource) -> bool:
    if user.is_admin or resource.owner_id == user.id:
        return True
    if user.is_superadmin:
        return True
    return False


def check_permission_correct(user, resource) -> bool:
    if user.is_superadmin:
        return True
    if user.is_admin and resource.owner_id == user.id:
        return True
    return False
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="middleware/auth.py",
            description="check_permission uses OR: any admin can modify ANY resource, any resource owner (even non-admin) can modify. Should be AND for admin+owner.",
            severity="security",
            line_range=(6, 6),
        ),
    ],
    known_clean=[
        KnownClean(
            file="middleware/auth.py",
            description="check_permission_correct uses AND for admin+owner, separate superadmin check — correct logic",
            line_range=(13, 18),
        ),
    ],
)

ALL = [ASYNC_CONTEXT_LEAK, BROKEN_AUTH_CHECK]
