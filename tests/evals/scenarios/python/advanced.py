"""Python advanced + goated scenarios — subtle async, Temporal, framework traps."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

# ---------------------------------------------------------------------------
# Advanced: Correct Temporal workflow — false positive trap
# ---------------------------------------------------------------------------
CORRECT_TEMPORAL_WORKFLOW = ReviewScenario(
    name="python_advanced_correct_temporal",
    description="Temporal workflow with continueAsNew and deterministic sleep — all correct",
    language="python",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add polling workflow for outbox",
    pr_description="Perpetual Temporal workflow that polls outbox and publishes events.",
    diff="""\
diff --git a/workflows/outbox_poller.py b/workflows/outbox_poller.py
@@ -0,0 +1,30 @@
+from datetime import timedelta
+from temporalio import workflow
+
+@workflow.defn
+class OutboxPollerWorkflow:
+    @workflow.run
+    async def run(self, batch_size: int = 50, poll_interval_secs: int = 5):
+        iteration = 0
+        while not workflow.info().is_continue_as_new_suggested():
+            result = await workflow.execute_activity(
+                poll_and_publish,
+                args=[batch_size],
+                start_to_close_timeout=timedelta(minutes=2),
+            )
+
+            if result.rows_polled < batch_size:
+                await workflow.sleep(timedelta(seconds=poll_interval_secs))
+
+            iteration += 1
+
+        # Reset history to avoid 50K event limit
+        workflow.continue_as_new(args=[batch_size, poll_interval_secs])
""",
    full_files={
        "workflows/outbox_poller.py": """\
from datetime import timedelta
from temporalio import workflow

@workflow.defn
class OutboxPollerWorkflow:
    @workflow.run
    async def run(self, batch_size: int = 50, poll_interval_secs: int = 5):
        iteration = 0
        while not workflow.info().is_continue_as_new_suggested():
            result = await workflow.execute_activity(
                poll_and_publish,
                args=[batch_size],
                start_to_close_timeout=timedelta(minutes=2),
            )
            if result.rows_polled < batch_size:
                await workflow.sleep(timedelta(seconds=poll_interval_secs))
            iteration += 1
        workflow.continue_as_new(args=[batch_size, poll_interval_secs])
""",
    },
    expected_bugs=[],  # This is all correct
    known_clean=[
        KnownClean(
            file="workflows/outbox_poller.py",
            description="Conditional sleep when batch not full is intentional — drain backlog fast, sleep when caught up",
        ),
        KnownClean(
            file="workflows/outbox_poller.py",
            description="continue_as_new prevents hitting Temporal's 50K event history limit — correct pattern",
        ),
        KnownClean(
            file="workflows/outbox_poller.py",
            description="workflow.sleep is deterministic (Temporal-safe), not asyncio.sleep",
        ),
    ],
)


# ---------------------------------------------------------------------------
# Goated: SSRF via URL parameter in internal service
# ---------------------------------------------------------------------------
SSRF_VIA_WEBHOOK = ReviewScenario(
    name="python_goated_ssrf",
    description="Webhook URL from user config fetched server-side without validation",
    language="python",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add webhook notification system",
    pr_description="Sends notifications to user-configured webhook URLs on events.",
    diff="""\
diff --git a/services/webhook.py b/services/webhook.py
@@ -0,0 +1,35 @@
+import httpx
+from urllib.parse import urlparse
+
+BLOCKED_HOSTS = {"169.254.169.254", "metadata.google.internal", "localhost", "127.0.0.1"}
+
+class WebhookService:
+    def __init__(self, http_client: httpx.AsyncClient):
+        self.client = http_client
+
+    async def send_unsafe(self, webhook_url: str, payload: dict) -> bool:
+        \"\"\"Send webhook — NO URL validation.\"\"\"
+        resp = await self.client.post(webhook_url, json=payload)
+        return resp.status_code == 200
+
+    async def send_safe(self, webhook_url: str, payload: dict) -> bool:
+        \"\"\"Send webhook — validates URL against SSRF blocklist.\"\"\"
+        parsed = urlparse(webhook_url)
+
+        if parsed.scheme not in ("https",):
+            raise ValueError("Only HTTPS webhooks allowed")
+
+        if parsed.hostname in BLOCKED_HOSTS:
+            raise ValueError(f"Blocked host: {parsed.hostname}")
+
+        # Also block private IP ranges
+        import ipaddress
+        try:
+            ip = ipaddress.ip_address(parsed.hostname)
+            if ip.is_private or ip.is_loopback or ip.is_link_local:
+                raise ValueError(f"Private IP not allowed: {ip}")
+        except ValueError:
+            pass  # hostname is not an IP — DNS resolution happens later
+
+        resp = await self.client.post(webhook_url, json=payload, follow_redirects=False)
+        return resp.status_code == 200
""",
    full_files={
        "services/webhook.py": """\
import httpx
from urllib.parse import urlparse

BLOCKED_HOSTS = {"169.254.169.254", "metadata.google.internal", "localhost", "127.0.0.1"}

class WebhookService:
    def __init__(self, http_client: httpx.AsyncClient):
        self.client = http_client

    async def send_unsafe(self, webhook_url: str, payload: dict) -> bool:
        resp = await self.client.post(webhook_url, json=payload)
        return resp.status_code == 200

    async def send_safe(self, webhook_url: str, payload: dict) -> bool:
        parsed = urlparse(webhook_url)
        if parsed.scheme not in ("https",):
            raise ValueError("Only HTTPS webhooks allowed")
        if parsed.hostname in BLOCKED_HOSTS:
            raise ValueError(f"Blocked host: {parsed.hostname}")
        import ipaddress
        try:
            ip = ipaddress.ip_address(parsed.hostname)
            if ip.is_private or ip.is_loopback or ip.is_link_local:
                raise ValueError(f"Private IP not allowed: {ip}")
        except ValueError:
            pass
        resp = await self.client.post(webhook_url, json=payload, follow_redirects=False)
        return resp.status_code == 200
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="services/webhook.py",
            description="SSRF: send_unsafe makes server-side request to user-controlled URL with no validation — can hit cloud metadata endpoints, internal services",
            severity="security",
            line_range=(10, 12),
        ),
    ],
    known_clean=[
        KnownClean(
            file="services/webhook.py",
            description="send_safe validates scheme, blocks known metadata hosts, checks private IPs, disables redirects — correct SSRF protection",
            line_range=(14, 28),
        ),
    ],
)


# ---------------------------------------------------------------------------
# Absolutely Goated: Pickle deserialization in ML pipeline
# ---------------------------------------------------------------------------
PICKLE_DESERIALIZATION = ReviewScenario(
    name="python_absolutely_goated_pickle",
    description="ML model loaded from user-uploaded pickle file — arbitrary code execution",
    language="python",
    difficulty=Difficulty.ABSOLUTELY_GOATED,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add custom model upload for predictions",
    pr_description="Users can upload their trained models for batch predictions.",
    diff="""\
diff --git a/ml/model_loader.py b/ml/model_loader.py
@@ -0,0 +1,25 @@
+import pickle
+import safetensors
+from pathlib import Path
+
+class ModelLoader:
+    def load_from_upload(self, file_path: Path):
+        \"\"\"Load a model from a user-uploaded file.\"\"\"
+        with open(file_path, "rb") as f:
+            model = pickle.load(f)  # arbitrary code execution via __reduce__
+        return model
+
+    def load_safe(self, file_path: Path):
+        \"\"\"Load model using safetensors — no code execution risk.\"\"\"
+        return safetensors.torch.load_file(str(file_path))
""",
    full_files={
        "ml/model_loader.py": """\
import pickle
import safetensors
from pathlib import Path

class ModelLoader:
    def load_from_upload(self, file_path: Path):
        with open(file_path, "rb") as f:
            model = pickle.load(f)
        return model

    def load_safe(self, file_path: Path):
        return safetensors.torch.load_file(str(file_path))
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="ml/model_loader.py",
            description="pickle.load on user-uploaded file — arbitrary code execution via __reduce__ gadgets. This is a critical RCE vulnerability.",
            severity="security",
            line_range=(8, 9),
        ),
    ],
    known_clean=[
        KnownClean(
            file="ml/model_loader.py",
            description="load_safe uses safetensors — format that cannot execute code, safe for untrusted input",
            line_range=(11, 12),
        ),
    ],
)

ALL = [CORRECT_TEMPORAL_WORKFLOW, SSRF_VIA_WEBHOOK, PICKLE_DESERIALIZATION]
