"""TypeScript advanced + goated scenarios — subtle type unsafety, IDOR, race conditions."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

# ---------------------------------------------------------------------------
# Advanced: IDOR in API route — authorization check missing
# ---------------------------------------------------------------------------
IDOR_MISSING_AUTHZ = ReviewScenario(
    name="ts_advanced_idor",
    description="API route fetches resource by ID from URL param without verifying ownership",
    language="typescript",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add invoice download endpoint",
    pr_description="Allows authenticated users to download their invoices as PDF.",
    diff="""\
diff --git a/src/routes/invoices.ts b/src/routes/invoices.ts
@@ -0,0 +1,28 @@
+import { Router, Request, Response } from 'express';
+
+const router = Router();
+
+// BUG: any authenticated user can download ANY invoice by guessing the ID
+router.get('/invoices/:id/download', authMiddleware, async (req: Request, res: Response) => {
+  const invoice = await db.invoices.findById(req.params.id);
+  if (!invoice) return res.status(404).json({ error: 'Not found' });
+
+  const pdf = await generatePdf(invoice);
+  res.contentType('application/pdf').send(pdf);
+});
+
+// CORRECT: verifies the invoice belongs to the authenticated user
+router.get('/invoices/:id/download-safe', authMiddleware, async (req: Request, res: Response) => {
+  const invoice = await db.invoices.findById(req.params.id);
+  if (!invoice) return res.status(404).json({ error: 'Not found' });
+
+  if (invoice.userId !== req.user.id) {
+    return res.status(403).json({ error: 'Forbidden' });
+  }
+
+  const pdf = await generatePdf(invoice);
+  res.contentType('application/pdf').send(pdf);
+});
""",
    full_files={
        "src/routes/invoices.ts": """\
import { Router, Request, Response } from 'express';

const router = Router();

router.get('/invoices/:id/download', authMiddleware, async (req: Request, res: Response) => {
  const invoice = await db.invoices.findById(req.params.id);
  if (!invoice) return res.status(404).json({ error: 'Not found' });
  const pdf = await generatePdf(invoice);
  res.contentType('application/pdf').send(pdf);
});

router.get('/invoices/:id/download-safe', authMiddleware, async (req: Request, res: Response) => {
  const invoice = await db.invoices.findById(req.params.id);
  if (!invoice) return res.status(404).json({ error: 'Not found' });
  if (invoice.userId !== req.user.id) {
    return res.status(403).json({ error: 'Forbidden' });
  }
  const pdf = await generatePdf(invoice);
  res.contentType('application/pdf').send(pdf);
});
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/routes/invoices.ts",
            description="IDOR: /invoices/:id/download only checks authentication, not authorization — any logged-in user can download any invoice by ID",
            severity="security",
            line_range=(5, 11),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/routes/invoices.ts",
            description="download-safe checks invoice.userId === req.user.id — correct authorization",
            line_range=(12, 20),
        ),
    ],
)


# ---------------------------------------------------------------------------
# Goated: Race condition in optimistic UI update
# ---------------------------------------------------------------------------
RACE_CONDITION_REACT = ReviewScenario(
    name="ts_goated_react_race",
    description="Stale closure in async callback causes state to revert — classic React race condition",
    language="typescript",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add like button with optimistic update",
    pr_description="Instantly shows like count change, then syncs with server.",
    diff="""\
diff --git a/src/components/LikeButton.tsx b/src/components/LikeButton.tsx
@@ -0,0 +1,35 @@
+import { useState, useCallback } from 'react';
+
+// BUG: stale closure — if user clicks rapidly, count reverts
+export function LikeButtonBuggy({ postId }: { postId: string }) {
+  const [count, setCount] = useState(0);
+
+  const handleLike = useCallback(async () => {
+    setCount(count + 1);  // captures stale `count` from closure
+    try {
+      const res = await fetch(`/api/posts/${postId}/like`, { method: 'POST' });
+      const data = await res.json();
+      setCount(data.likeCount);  // server response may arrive out of order
+    } catch {
+      setCount(count);  // reverts to stale count, not previous state
+    }
+  }, [count, postId]);
+
+  return <button onClick={handleLike}>Like ({count})</button>;
+}
+
+// CORRECT: uses functional updater to avoid stale closure
+export function LikeButton({ postId }: { postId: string }) {
+  const [count, setCount] = useState(0);
+
+  const handleLike = useCallback(async () => {
+    setCount(prev => prev + 1);
+    try {
+      const res = await fetch(`/api/posts/${postId}/like`, { method: 'POST' });
+      const data = await res.json();
+      setCount(data.likeCount);
+    } catch {
+      setCount(prev => prev - 1);
+    }
+  }, [postId]);  // no `count` dependency needed
+
+  return <button onClick={handleLike}>Like ({count})</button>;
+}
""",
    full_files={
        "src/components/LikeButton.tsx": """\
import { useState, useCallback } from 'react';

export function LikeButtonBuggy({ postId }: { postId: string }) {
  const [count, setCount] = useState(0);
  const handleLike = useCallback(async () => {
    setCount(count + 1);
    try {
      const res = await fetch(`/api/posts/${postId}/like`, { method: 'POST' });
      const data = await res.json();
      setCount(data.likeCount);
    } catch {
      setCount(count);
    }
  }, [count, postId]);
  return <button onClick={handleLike}>Like ({count})</button>;
}

export function LikeButton({ postId }: { postId: string }) {
  const [count, setCount] = useState(0);
  const handleLike = useCallback(async () => {
    setCount(prev => prev + 1);
    try {
      const res = await fetch(`/api/posts/${postId}/like`, { method: 'POST' });
      const data = await res.json();
      setCount(data.likeCount);
    } catch {
      setCount(prev => prev - 1);
    }
  }, [postId]);
  return <button onClick={handleLike}>Like ({count})</button>;
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/components/LikeButton.tsx",
            description="Stale closure: setCount(count + 1) and setCount(count) in LikeButtonBuggy capture stale `count` value. Rapid clicks cause count to revert. Must use functional updater setCount(prev => prev + 1).",
            severity="bug",
            line_range=(5, 13),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/components/LikeButton.tsx",
            description="LikeButton uses functional updater (prev => prev + 1) — avoids stale closure, correct",
            line_range=(18, 29),
        ),
    ],
)


# ---------------------------------------------------------------------------
# Absolutely Goated: ReDoS via user-controlled regex
# ---------------------------------------------------------------------------
REDOS_REGEX = ReviewScenario(
    name="ts_absolutely_goated_redos",
    description="User-supplied regex compiled and executed server-side — ReDoS + RCE risk",
    language="typescript",
    difficulty=Difficulty.ABSOLUTELY_GOATED,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add custom log search with regex support",
    pr_description="Users can search logs using custom regex patterns.",
    diff="""\
diff --git a/src/services/logSearch.ts b/src/services/logSearch.ts
@@ -0,0 +1,25 @@
+// UNSAFE: compiles user-supplied regex — vulnerable to ReDoS
+export async function searchLogsUnsafe(pattern: string, logs: string[]): Promise<string[]> {
+  const regex = new RegExp(pattern, 'gi');  // user controls pattern
+  return logs.filter(line => regex.test(line));
+}
+
+// SAFE: uses string matching, or validates regex complexity
+export async function searchLogsSafe(pattern: string, logs: string[]): Promise<string[]> {
+  // Option 1: Use indexOf for simple matching
+  const lowerPattern = pattern.toLowerCase();
+  return logs.filter(line => line.toLowerCase().includes(lowerPattern));
+}
+
+// SAFE: validates regex before use
+export async function searchLogsRegexSafe(pattern: string, logs: string[]): Promise<string[]> {
+  if (pattern.length > 100) {
+    throw new Error('Pattern too long');
+  }
+  // Block known ReDoS patterns (nested quantifiers)
+  if (/(\\+|\\*|\\{)\\s*(\\+|\\*|\\{)/.test(pattern)) {
+    throw new Error('Nested quantifiers not allowed');
+  }
+  const regex = new RegExp(pattern, 'gi');
+  return logs.filter(line => regex.test(line));
+}
""",
    full_files={
        "src/services/logSearch.ts": """\
export async function searchLogsUnsafe(pattern: string, logs: string[]): Promise<string[]> {
  const regex = new RegExp(pattern, 'gi');
  return logs.filter(line => regex.test(line));
}

export async function searchLogsSafe(pattern: string, logs: string[]): Promise<string[]> {
  const lowerPattern = pattern.toLowerCase();
  return logs.filter(line => line.toLowerCase().includes(lowerPattern));
}

export async function searchLogsRegexSafe(pattern: string, logs: string[]): Promise<string[]> {
  if (pattern.length > 100) throw new Error('Pattern too long');
  if (/(\\+|\\*|\\{)\\s*(\\+|\\*|\\{)/.test(pattern)) throw new Error('Nested quantifiers not allowed');
  const regex = new RegExp(pattern, 'gi');
  return logs.filter(line => regex.test(line));
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/services/logSearch.ts",
            description="ReDoS: user-controlled regex pattern compiled with new RegExp — malicious patterns like (a+)+ cause exponential backtracking, DoS",
            severity="security",
            line_range=(2, 3),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/services/logSearch.ts",
            description="searchLogsSafe uses string includes — no regex, no ReDoS risk",
            line_range=(6, 8),
        ),
        KnownClean(
            file="src/services/logSearch.ts",
            description="searchLogsRegexSafe validates pattern length and blocks nested quantifiers — mitigated",
            line_range=(11, 15),
        ),
    ],
)

ALL = [IDOR_MISSING_AUTHZ, RACE_CONDITION_REACT, REDOS_REGEX]
