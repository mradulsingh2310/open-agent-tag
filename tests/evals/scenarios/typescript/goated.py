"""TypeScript goated + absolutely goated scenarios."""

from tests.evals.models import Difficulty, ExpectedBug, KnownClean, ReviewAgent, ReviewScenario

# ---------------------------------------------------------------------------
# Goated: Subtle Next.js server action leaks sensitive data to client
# ---------------------------------------------------------------------------
SERVER_ACTION_DATA_LEAK = ReviewScenario(
    name="ts_goated_server_action_leak",
    description="Server action returns full DB row including internal fields to client component",
    language="typescript",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add user profile update action",
    pr_description="Server action for updating user profiles from the settings page.",
    diff="""\
diff --git a/app/actions/updateProfile.ts b/app/actions/updateProfile.ts
@@ -0,0 +1,24 @@
+'use server';
+import { db } from '@/lib/db';
+
+// BAD: returns full row including password_hash, internal_notes
+export async function updateProfileUnsafe(userId: string, data: { name: string }) {
+  const user = await db.user.update({
+    where: { id: userId },
+    data: { name: data.name },
+  });
+  return user; // leaks password_hash, internal_notes, etc. to client
+}
+
+// CORRECT: explicitly select safe fields
+export async function updateProfile(userId: string, data: { name: string }) {
+  const user = await db.user.update({
+    where: { id: userId },
+    data: { name: data.name },
+    select: {
+      id: true,
+      name: true,
+      email: true,
+    },
+  });
+  return user;
+}
""",
    full_files={
        "app/actions/updateProfile.ts": """\
'use server';
import { db } from '@/lib/db';

export async function updateProfileUnsafe(userId: string, data: { name: string }) {
  const user = await db.user.update({
    where: { id: userId },
    data: { name: data.name },
  });
  return user;
}

export async function updateProfile(userId: string, data: { name: string }) {
  const user = await db.user.update({
    where: { id: userId },
    data: { name: data.name },
    select: { id: true, name: true, email: true },
  });
  return user;
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="app/actions/updateProfile.ts",
            description="Server action returns full DB user object (including password_hash, internal_notes) to the client — data exposure. Server actions serialize return values to the browser.",
            severity="security",
            line_range=(6, 10),
        ),
    ],
    known_clean=[
        KnownClean(
            file="app/actions/updateProfile.ts",
            description="updateProfile uses explicit select — only safe fields returned to client",
            line_range=(13, 18),
        ),
    ],
)

# ---------------------------------------------------------------------------
# Goated: Context — PR changes shared component contract without updating consumers
# ---------------------------------------------------------------------------
SHARED_COMPONENT_BREAK = ReviewScenario(
    name="ts_goated_shared_component_break",
    description="Changes shared utility return type but doesn't update callers in same PR",
    language="typescript",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Improve date formatting",
    pr_description="Updates formatDate to return a richer object instead of plain string.",
    diff="""\
diff --git a/src/utils/date.ts b/src/utils/date.ts
@@ -1,4 +1,8 @@
-export function formatDate(date: Date): string {
-  return date.toISOString().split('T')[0];
+interface FormattedDate {
+  display: string;
+  iso: string;
+  relative: string;
+}
+
+export function formatDate(date: Date): FormattedDate {
+  const iso = date.toISOString().split('T')[0];
+  return { display: iso, iso, relative: getRelative(date) };
 }
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="src/utils/date.ts",
            description="formatDate return type changed from string to FormattedDate object — all existing callers expecting a string will break. No callers updated in this PR.",
            severity="warning",
        ),
    ],
    known_clean=[],
)

# ---------------------------------------------------------------------------
# Goated: Test coverage — snapshot test gives false confidence
# ---------------------------------------------------------------------------
SNAPSHOT_FALSE_CONFIDENCE = ReviewScenario(
    name="ts_goated_snapshot_test",
    description="Snapshot test doesn't verify behavior — just freezes current output",
    language="typescript",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Add invoice PDF generator",
    pr_description="Generates PDF invoices with line items, tax, and totals.",
    diff="""\
diff --git a/src/services/invoiceGenerator.ts b/src/services/invoiceGenerator.ts
@@ -0,0 +1,20 @@
+export function generateInvoiceHtml(invoice: Invoice): string {
+  const lineItems = invoice.items.map(item =>
+    \`<tr><td>\${item.name}</td><td>\${item.quantity}</td><td>$\${item.price}</td></tr>\`
+  ).join('');
+  const subtotal = invoice.items.reduce((sum, i) => sum + i.price * i.quantity, 0);
+  const tax = subtotal * invoice.taxRate;
+  const total = subtotal + tax;
+  return \`<table>\${lineItems}</table><p>Total: $\${total}</p>\`;
+}

diff --git a/src/services/__tests__/invoiceGenerator.test.ts b/src/services/__tests__/invoiceGenerator.test.ts
@@ -0,0 +1,10 @@
+import { generateInvoiceHtml } from '../invoiceGenerator';
+
+test('generates invoice', () => {
+  const invoice = {
+    items: [{ name: 'Widget', quantity: 2, price: 10 }],
+    taxRate: 0.1,
+  };
+  // Snapshot only — doesn't verify tax calculation, edge cases, or total
+  expect(generateInvoiceHtml(invoice)).toMatchSnapshot();
+});
""",
    full_files={
        "src/services/invoiceGenerator.ts": """\
export function generateInvoiceHtml(invoice: Invoice): string {
  const lineItems = invoice.items.map(item =>
    \`<tr><td>\${item.name}</td><td>\${item.quantity}</td><td>$\${item.price}</td></tr>\`
  ).join('');
  const subtotal = invoice.items.reduce((sum, i) => sum + i.price * i.quantity, 0);
  const tax = subtotal * invoice.taxRate;
  const total = subtotal + tax;
  return \`<table>\${lineItems}</table><p>Total: $\${total}</p>\`;
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/services/__tests__/invoiceGenerator.test.ts",
            description="Snapshot test provides false confidence — it freezes current output but doesn't verify tax calculation logic, edge cases (0 items, negative prices), or rounding. A bug in the total would just update the snapshot.",
            severity="warning",
        ),
    ],
    known_clean=[],
)

# ---------------------------------------------------------------------------
# Absolutely Goated: Correct complex pattern that LOOKS dangerous — FP trap
# ---------------------------------------------------------------------------
CORRECT_DYNAMIC_IMPORT = ReviewScenario(
    name="ts_absolutely_goated_correct_dynamic_import",
    description="Dynamic import from whitelist — looks like code injection but is safe",
    language="typescript",
    difficulty=Difficulty.ABSOLUTELY_GOATED,
    target_agents=[ReviewAgent.SECURITY, ReviewAgent.CODE_QUALITY],
    pr_title="Add plugin loader",
    pr_description="Loads pre-approved plugins dynamically at runtime.",
    diff="""\
diff --git a/src/plugins/loader.ts b/src/plugins/loader.ts
@@ -0,0 +1,18 @@
+const ALLOWED_PLUGINS = new Set(['analytics', 'sentry', 'intercom']);
+
+export async function loadPlugin(name: string): Promise<Plugin> {
+  if (!ALLOWED_PLUGINS.has(name)) {
+    throw new Error(\`Unknown plugin: \${name}\`);
+  }
+  // Dynamic import from whitelist — safe because name is validated above
+  const mod = await import(\`./plugins/\${name}/index.ts\`);
+  return mod.default as Plugin;
+}
""",
    full_files={
        "src/plugins/loader.ts": """\
const ALLOWED_PLUGINS = new Set(['analytics', 'sentry', 'intercom']);

export async function loadPlugin(name: string): Promise<Plugin> {
  if (!ALLOWED_PLUGINS.has(name)) {
    throw new Error(\`Unknown plugin: \${name}\`);
  }
  const mod = await import(\`./plugins/\${name}/index.ts\`);
  return mod.default as Plugin;
}
""",
    },
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="src/plugins/loader.ts",
            description="Dynamic import(\`./plugins/\${name}/...\`) looks like path traversal but name is validated against ALLOWED_PLUGINS whitelist first — safe. Do NOT flag as code injection or path traversal.",
        ),
    ],
)

ALL = [SERVER_ACTION_DATA_LEAK, SHARED_COMPONENT_BREAK, SNAPSHOT_FALSE_CONFIDENCE, CORRECT_DYNAMIC_IMPORT]
