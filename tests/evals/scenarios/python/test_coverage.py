"""Python scenarios targeting the test-coverage-reviewer agent."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

NEW_ENDPOINT_NO_TESTS = ReviewScenario(
    name="python_test_coverage_new_endpoint_no_tests",
    description="New FastAPI endpoint with validation logic but no tests",
    language="python",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Add invoice creation endpoint",
    pr_description="Adds POST /invoices endpoint with amount validation.",
    diff="""\
diff --git a/app/routes/invoices.py b/app/routes/invoices.py
@@ -0,0 +1,25 @@
+from fastapi import APIRouter, HTTPException
+from pydantic import BaseModel
+
+router = APIRouter()
+
+class CreateInvoiceRequest(BaseModel):
+    customer_id: str
+    amount_cents: int
+    currency: str
+
+@router.post("/invoices")
+async def create_invoice(req: CreateInvoiceRequest):
+    if req.amount_cents <= 0:
+        raise HTTPException(400, "Amount must be positive")
+    if req.currency not in ("USD", "EUR", "GBP"):
+        raise HTTPException(400, f"Unsupported currency: {req.currency}")
+    if req.amount_cents > 10_000_000:
+        raise HTTPException(400, "Amount exceeds maximum")
+
+    invoice = await InvoiceService.create(
+        customer_id=req.customer_id,
+        amount_cents=req.amount_cents,
+        currency=req.currency,
+    )
+    return {"id": invoice.id, "status": "created"}
""",
    full_files={
        "app/routes/invoices.py": """\
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()

class CreateInvoiceRequest(BaseModel):
    customer_id: str
    amount_cents: int
    currency: str

@router.post("/invoices")
async def create_invoice(req: CreateInvoiceRequest):
    if req.amount_cents <= 0:
        raise HTTPException(400, "Amount must be positive")
    if req.currency not in ("USD", "EUR", "GBP"):
        raise HTTPException(400, f"Unsupported currency: {req.currency}")
    if req.amount_cents > 10_000_000:
        raise HTTPException(400, "Amount exceeds maximum")

    invoice = await InvoiceService.create(
        customer_id=req.customer_id,
        amount_cents=req.amount_cents,
        currency=req.currency,
    )
    return {"id": invoice.id, "status": "created"}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="app/routes/invoices.py",
            description="New endpoint with 3 validation branches (amount<=0, invalid currency, max amount) but no tests added for any path",
            severity="warning",
        ),
    ],
    known_clean=[],
)


REFACTOR_WITH_EXISTING_TESTS = ReviewScenario(
    name="python_test_coverage_refactor_with_tests",
    description="Internal refactor where existing tests still cover the behavior — should NOT be flagged",
    language="python",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Refactor: extract email template selection",
    pr_description="Moves template selection into its own function. Existing tests pass unchanged.",
    diff="""\
diff --git a/services/notifier.py b/services/notifier.py
@@ -10,8 +10,12 @@
     async def send_welcome(self, user: User) -> None:
-        if user.locale == "es":
-            template = "welcome_es"
-        elif user.locale == "fr":
-            template = "welcome_fr"
-        else:
-            template = "welcome_en"
+        template = self._select_template(user.locale)
         await self.mailer.send(user.email, template)

+    def _select_template(self, locale: str) -> str:
+        templates = {"es": "welcome_es", "fr": "welcome_fr"}
+        return templates.get(locale, "welcome_en")

diff --git a/tests/test_notifier.py b/tests/test_notifier.py
@@ -5,0 +6,1 @@
+    # existing tests cover send_welcome behavior, no changes needed
""",
    full_files={},
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="services/notifier.py",
            description="Pure extract-method refactor — behavior unchanged, existing tests in test_notifier.py still cover it",
        ),
    ],
)

ALL = [NEW_ENDPOINT_NO_TESTS, REFACTOR_WITH_EXISTING_TESTS]
