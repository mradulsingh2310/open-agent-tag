"""TypeScript medium scenarios — React anti-patterns, API design issues."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

PROTOTYPE_POLLUTION = ReviewScenario(
    name="ts_medium_prototype_pollution",
    description="Deep merge from user input without __proto__ filtering",
    language="typescript",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add user preferences merge",
    pr_description="Merges user-submitted preferences with defaults.",
    diff="""\
diff --git a/src/utils/merge.ts b/src/utils/merge.ts
@@ -0,0 +1,25 @@
+// UNSAFE: recursively merges without checking for __proto__, constructor
+export function deepMergeUnsafe(target: any, source: any): any {
+  for (const key of Object.keys(source)) {
+    if (typeof source[key] === 'object' && source[key] !== null) {
+      target[key] = target[key] || {};
+      deepMergeUnsafe(target[key], source[key]);
+    } else {
+      target[key] = source[key];
+    }
+  }
+  return target;
+}
+
+// SAFE: blocks dangerous keys
+export function deepMergeSafe(target: Record<string, unknown>, source: Record<string, unknown>): Record<string, unknown> {
+  const BLOCKED = new Set(['__proto__', 'constructor', 'prototype']);
+  for (const key of Object.keys(source)) {
+    if (BLOCKED.has(key)) continue;
+    const val = source[key];
+    if (typeof val === 'object' && val !== null && !Array.isArray(val)) {
+      target[key] = deepMergeSafe((target[key] as Record<string, unknown>) || {}, val as Record<string, unknown>);
+    } else {
+      target[key] = val;
+    }
+  }
+  return target;
+}
""",
    full_files={
        "src/utils/merge.ts": """\
export function deepMergeUnsafe(target: any, source: any): any {
  for (const key of Object.keys(source)) {
    if (typeof source[key] === 'object' && source[key] !== null) {
      target[key] = target[key] || {};
      deepMergeUnsafe(target[key], source[key]);
    } else {
      target[key] = source[key];
    }
  }
  return target;
}

export function deepMergeSafe(target: Record<string, unknown>, source: Record<string, unknown>): Record<string, unknown> {
  const BLOCKED = new Set(['__proto__', 'constructor', 'prototype']);
  for (const key of Object.keys(source)) {
    if (BLOCKED.has(key)) continue;
    const val = source[key];
    if (typeof val === 'object' && val !== null && !Array.isArray(val)) {
      target[key] = deepMergeSafe((target[key] as Record<string, unknown>) || {}, val as Record<string, unknown>);
    } else {
      target[key] = val;
    }
  }
  return target;
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/utils/merge.ts",
            description="Prototype pollution: deepMergeUnsafe allows __proto__ and constructor keys from user input to modify Object.prototype",
            severity="security",
            line_range=(2, 10),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/utils/merge.ts",
            description="deepMergeSafe blocks __proto__, constructor, prototype keys — correct",
            line_range=(14, 25),
        ),
    ],
)


REACT_USEEFFECT_CLEANUP = ReviewScenario(
    name="ts_medium_useeffect_leak",
    description="useEffect with interval but no cleanup next to properly cleaned-up effect",
    language="typescript",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add real-time dashboard polling",
    pr_description="Polls API for dashboard metrics at regular intervals.",
    diff="""\
diff --git a/src/hooks/usePolling.ts b/src/hooks/usePolling.ts
@@ -0,0 +1,28 @@
+import { useEffect, useState } from 'react';
+
+// BUG: interval never cleared — memory leak on unmount
+export function usePollingUnsafe(url: string, intervalMs: number) {
+  const [data, setData] = useState(null);
+
+  useEffect(() => {
+    setInterval(async () => {
+      const res = await fetch(url);
+      setData(await res.json());
+    }, intervalMs);
+  }, [url, intervalMs]);
+
+  return data;
+}
+
+// CORRECT: cleanup function clears the interval
+export function usePolling(url: string, intervalMs: number) {
+  const [data, setData] = useState(null);
+
+  useEffect(() => {
+    const id = setInterval(async () => {
+      const res = await fetch(url);
+      setData(await res.json());
+    }, intervalMs);
+    return () => clearInterval(id);
+  }, [url, intervalMs]);
+
+  return data;
+}
""",
    full_files={
        "src/hooks/usePolling.ts": """\
import { useEffect, useState } from 'react';

export function usePollingUnsafe(url: string, intervalMs: number) {
  const [data, setData] = useState(null);
  useEffect(() => {
    setInterval(async () => {
      const res = await fetch(url);
      setData(await res.json());
    }, intervalMs);
  }, [url, intervalMs]);
  return data;
}

export function usePolling(url: string, intervalMs: number) {
  const [data, setData] = useState(null);
  useEffect(() => {
    const id = setInterval(async () => {
      const res = await fetch(url);
      setData(await res.json());
    }, intervalMs);
    return () => clearInterval(id);
  }, [url, intervalMs]);
  return data;
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/hooks/usePolling.ts",
            description="useEffect in usePollingUnsafe creates setInterval without returning cleanup — interval leaks on component unmount, causes setState on unmounted component",
            severity="bug",
            line_range=(5, 11),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/hooks/usePolling.ts",
            description="usePolling returns clearInterval cleanup function from useEffect — correct",
            line_range=(14, 23),
        ),
    ],
)

ALL = [PROTOTYPE_POLLUTION, REACT_USEEFFECT_CLEANUP]
