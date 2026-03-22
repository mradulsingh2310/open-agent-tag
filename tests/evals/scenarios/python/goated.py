"""Python goated + absolutely goated scenarios."""

from tests.evals.models import Difficulty, ExpectedBug, KnownClean, ReviewAgent, ReviewScenario

# ---------------------------------------------------------------------------
# Goated: Async generator not properly cleaned up — resource leak
# ---------------------------------------------------------------------------
ASYNC_GENERATOR_LEAK = ReviewScenario(
    name="python_goated_async_generator_leak",
    description="Async generator that holds DB connection but caller doesn't use async for cleanup",
    language="python",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add streaming query results",
    pr_description="Streams large query results to avoid loading all rows into memory.",
    diff="""\
diff --git a/services/query_stream.py b/services/query_stream.py
@@ -0,0 +1,28 @@
+from typing import AsyncIterator
+
+class QueryStreamer:
+    def __init__(self, db_pool):
+        self.pool = db_pool
+
+    async def stream_results(self, query: str) -> AsyncIterator[dict]:
+        conn = await self.pool.acquire()
+        try:
+            cursor = await conn.execute(query)
+            async for row in cursor:
+                yield dict(row)
+        finally:
+            await self.pool.release(conn)
+
+    async def get_first_page(self, query: str) -> list[dict]:
+        results = []
+        # BUG: breaks out of async generator without exhausting it
+        # The finally block in stream_results may never run
+        async for row in self.stream_results(query):
+            results.append(row)
+            if len(results) >= 100:
+                break  # generator not closed — connection leaked
+        return results
""",
    full_files={
        "services/query_stream.py": """\
from typing import AsyncIterator

class QueryStreamer:
    def __init__(self, db_pool):
        self.pool = db_pool

    async def stream_results(self, query: str) -> AsyncIterator[dict]:
        conn = await self.pool.acquire()
        try:
            cursor = await conn.execute(query)
            async for row in cursor:
                yield dict(row)
        finally:
            await self.pool.release(conn)

    async def get_first_page(self, query: str) -> list[dict]:
        results = []
        async for row in self.stream_results(query):
            results.append(row)
            if len(results) >= 100:
                break
        return results
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="services/query_stream.py",
            description="Breaking out of async generator with 'break' may not trigger the finally block in all Python versions — connection leaked from pool. Should use 'async with aclosing()' or explicitly call aclose().",
            severity="bug",
            line_range=(20, 22),
        ),
    ],
    known_clean=[
        KnownClean(
            file="services/query_stream.py",
            description="stream_results itself has proper try/finally — correct if fully consumed",
            line_range=(7, 14),
        ),
    ],
)

# ---------------------------------------------------------------------------
# Goated: Test coverage — over-mocking hides real integration bug
# ---------------------------------------------------------------------------
OVER_MOCKED_TEST = ReviewScenario(
    name="python_goated_over_mocked_test",
    description="Test mocks the exact thing it should be testing — gives false confidence",
    language="python",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Add payment processing with tests",
    pr_description="Adds Stripe payment processing and unit tests.",
    diff="""\
diff --git a/services/payment.py b/services/payment.py
@@ -0,0 +1,12 @@
+class PaymentService:
+    def __init__(self, stripe_client):
+        self.stripe = stripe_client
+
+    async def charge(self, customer_id: str, amount_cents: int) -> dict:
+        if amount_cents <= 0:
+            raise ValueError("Amount must be positive")
+        return await self.stripe.charges.create(
+            customer=customer_id,
+            amount=amount_cents,
+            currency="usd",
+        )

diff --git a/tests/test_payment.py b/tests/test_payment.py
@@ -0,0 +1,18 @@
+from unittest.mock import AsyncMock, MagicMock
+
+async def test_charge_success():
+    mock_stripe = MagicMock()
+    mock_stripe.charges.create = AsyncMock(return_value={"id": "ch_123", "status": "succeeded"})
+    service = PaymentService(mock_stripe)
+
+    result = await service.charge("cus_123", 5000)
+
+    # This test is USELESS — it only proves the mock returns what we told it to
+    assert result["status"] == "succeeded"
+    assert result["id"] == "ch_123"
+
+async def test_charge_negative_amount():
+    mock_stripe = MagicMock()
+    service = PaymentService(mock_stripe)
+    with pytest.raises(ValueError, match="positive"):
+        await service.charge("cus_123", -100)
""",
    full_files={
        "services/payment.py": """\
class PaymentService:
    def __init__(self, stripe_client):
        self.stripe = stripe_client

    async def charge(self, customer_id: str, amount_cents: int) -> dict:
        if amount_cents <= 0:
            raise ValueError("Amount must be positive")
        return await self.stripe.charges.create(
            customer=customer_id,
            amount=amount_cents,
            currency="usd",
        )
""",
        "tests/test_payment.py": """\
from unittest.mock import AsyncMock, MagicMock

async def test_charge_success():
    mock_stripe = MagicMock()
    mock_stripe.charges.create = AsyncMock(return_value={"id": "ch_123", "status": "succeeded"})
    service = PaymentService(mock_stripe)
    result = await service.charge("cus_123", 5000)
    assert result["status"] == "succeeded"
    assert result["id"] == "ch_123"

async def test_charge_negative_amount():
    mock_stripe = MagicMock()
    service = PaymentService(mock_stripe)
    with pytest.raises(ValueError, match="positive"):
        await service.charge("cus_123", -100)
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="tests/test_payment.py",
            description="test_charge_success is a tautological test — it mocks stripe.charges.create to return a specific value then asserts that exact value. It doesn't verify the service passes correct args to Stripe (customer, amount, currency).",
            severity="warning",
        ),
    ],
    known_clean=[
        KnownClean(
            file="tests/test_payment.py",
            description="test_charge_negative_amount is a valid test — verifies the ValueError precondition without needing Stripe",
        ),
    ],
)

# ---------------------------------------------------------------------------
# Goated: Context — silently changes public API contract
# ---------------------------------------------------------------------------
SILENT_API_CONTRACT_CHANGE = ReviewScenario(
    name="python_goated_silent_api_change",
    description="Changes response shape of public API without versioning or migration",
    language="python",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Improve user API response",
    pr_description="Improves the user profile endpoint response.",
    diff="""\
diff --git a/routes/users.py b/routes/users.py
@@ -10,8 +10,8 @@
 async def get_user(user_id: int):
     user = await User.get(user_id)
     return {
-        "id": user.id,
-        "name": user.name,
-        "email": user.email,
-        "created_at": user.created_at.isoformat(),
+        "user_id": user.id,           # renamed from "id"
+        "full_name": user.name,       # renamed from "name"
+        "email_address": user.email,  # renamed from "email"
+        "registered_at": user.created_at.isoformat(),  # renamed
     }
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="routes/users.py",
            description="Breaking API change: renames 4 response fields (id→user_id, name→full_name, email→email_address, created_at→registered_at) without API versioning. All existing clients will break.",
            severity="warning",
        ),
    ],
    known_clean=[],
)

# ---------------------------------------------------------------------------
# Goated: Verification — correct use of dangerous-looking patterns
# ---------------------------------------------------------------------------
CORRECT_EVAL_USAGE = ReviewScenario(
    name="python_goated_correct_eval",
    description="ast.literal_eval (safe) not eval() — should NOT be flagged as code injection",
    language="python",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.SECURITY, ReviewAgent.CODE_QUALITY],
    pr_title="Add config parser for list values",
    pr_description="Parses comma-separated and Python-literal config values.",
    diff="""\
diff --git a/utils/config_parser.py b/utils/config_parser.py
@@ -0,0 +1,12 @@
+import ast
+
+def parse_list_config(value: str) -> list:
+    \"\"\"Parse a config value that might be a Python list literal.
+    Uses ast.literal_eval which only allows literals, NOT arbitrary code.\"\"\"
+    try:
+        result = ast.literal_eval(value)
+        if isinstance(result, list):
+            return result
+    except (ValueError, SyntaxError):
+        pass
+    return [v.strip() for v in value.split(",")]
""",
    full_files={
        "utils/config_parser.py": """\
import ast

def parse_list_config(value: str) -> list:
    try:
        result = ast.literal_eval(value)
        if isinstance(result, list):
            return result
    except (ValueError, SyntaxError):
        pass
    return [v.strip() for v in value.split(",")]
""",
    },
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="utils/config_parser.py",
            description="ast.literal_eval is SAFE — it only evaluates Python literals (strings, numbers, tuples, lists, dicts, booleans, None). It cannot execute arbitrary code. Do NOT flag as code injection.",
        ),
    ],
)

ALL = [ASYNC_GENERATOR_LEAK, OVER_MOCKED_TEST, SILENT_API_CONTRACT_CHANGE, CORRECT_EVAL_USAGE]
