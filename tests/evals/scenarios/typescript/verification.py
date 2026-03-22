"""TypeScript verification scenarios — FP suppression and severity accuracy."""

from tests.evals.models import Difficulty, ExpectedBug, KnownClean, ReviewAgent, ReviewScenario

CORRECT_NULLISH_COALESCING = ReviewScenario(
    name="ts_verification_correct_nullish",
    description="?? operator used correctly for defaults — not a bug. FP trap.",
    language="typescript",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add config defaults",
    pr_description="Uses nullish coalescing for config fallbacks.",
    diff="""\
diff --git a/src/config/defaults.ts b/src/config/defaults.ts
@@ -0,0 +1,12 @@
+interface AppConfig {
+  port: number;
+  debug: boolean;
+  logLevel: string;
+}
+
+export function resolveConfig(env: Partial<AppConfig>): AppConfig {
+  return {
+    port: env.port ?? 3000,
+    debug: env.debug ?? false,      // ?? correctly preserves false
+    logLevel: env.logLevel ?? 'info',
+  };
+}
""",
    full_files={
        "src/config/defaults.ts": """\
interface AppConfig {
  port: number;
  debug: boolean;
  logLevel: string;
}

export function resolveConfig(env: Partial<AppConfig>): AppConfig {
  return {
    port: env.port ?? 3000,
    debug: env.debug ?? false,
    logLevel: env.logLevel ?? 'info',
  };
}
""",
    },
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="src/config/defaults.ts",
            description="?? (nullish coalescing) correctly preserves falsy values like 0 and false — unlike || which would override them. Do NOT suggest changing to ||.",
        ),
    ],
)

MEMORY_LEAK_IN_CACHE = ReviewScenario(
    name="ts_verification_memory_leak_cache",
    description="Unbounded Map cache that never evicts — memory leak in long-running server",
    language="typescript",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add API response caching",
    pr_description="Caches expensive API responses in memory.",
    diff="""\
diff --git a/src/services/apiCache.ts b/src/services/apiCache.ts
@@ -0,0 +1,20 @@
+const cache = new Map<string, { data: unknown; timestamp: number }>();
+
+export async function cachedFetch(url: string, ttlMs: number = 60000): Promise<unknown> {
+  const cached = cache.get(url);
+  if (cached && Date.now() - cached.timestamp < ttlMs) {
+    return cached.data;
+  }
+
+  const res = await fetch(url);
+  const data = await res.json();
+
+  // BUG: entries are never evicted after TTL — Map grows forever
+  // Old entries stay in memory even though they're expired
+  cache.set(url, { data, timestamp: Date.now() });
+  return data;
+}
""",
    full_files={
        "src/services/apiCache.ts": """\
const cache = new Map<string, { data: unknown; timestamp: number }>();

export async function cachedFetch(url: string, ttlMs: number = 60000): Promise<unknown> {
  const cached = cache.get(url);
  if (cached && Date.now() - cached.timestamp < ttlMs) {
    return cached.data;
  }

  const res = await fetch(url);
  const data = await res.json();

  cache.set(url, { data, timestamp: Date.now() });
  return data;
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/services/apiCache.ts",
            description="Unbounded Map cache — expired entries are never removed, only overwritten on re-fetch. Unique URLs accumulate forever, causing memory leak in long-running Node process.",
            severity="warning",
            line_range=(1, 14),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/services/apiCache.ts",
            description="TTL check logic itself is correct — returns cached data if within TTL window",
            line_range=(4, 6),
        ),
    ],
)

CORRECT_ERROR_BOUNDARY = ReviewScenario(
    name="ts_verification_correct_error_boundary",
    description="React Error Boundary pattern — componentDidCatch is NOT exception swallowing. FP trap.",
    language="typescript",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.CODE_QUALITY, ReviewAgent.SECURITY],
    pr_title="Add error boundary for dashboard",
    pr_description="Catches rendering errors and shows fallback UI instead of white screen.",
    diff="""\
diff --git a/src/components/ErrorBoundary.tsx b/src/components/ErrorBoundary.tsx
@@ -0,0 +1,25 @@
+import React, { Component, ErrorInfo } from 'react';
+
+interface State { hasError: boolean; error: Error | null; }
+
+export class ErrorBoundary extends Component<{ children: React.ReactNode; fallback?: React.ReactNode }, State> {
+  state: State = { hasError: false, error: null };
+
+  static getDerivedStateFromError(error: Error): State {
+    return { hasError: true, error };
+  }
+
+  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
+    console.error('ErrorBoundary caught:', error, errorInfo);
+    // Report to monitoring service
+    reportError(error, { componentStack: errorInfo.componentStack });
+  }
+
+  render() {
+    if (this.state.hasError) {
+      return this.props.fallback ?? <h1>Something went wrong.</h1>;
+    }
+    return this.props.children;
+  }
+}
""",
    full_files={
        "src/components/ErrorBoundary.tsx": """\
import React, { Component, ErrorInfo } from 'react';

interface State { hasError: boolean; error: Error | null; }

export class ErrorBoundary extends Component<{ children: React.ReactNode; fallback?: React.ReactNode }, State> {
  state: State = { hasError: false, error: null };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error };
  }

  componentDidCatch(error: Error, errorInfo: ErrorInfo) {
    console.error('ErrorBoundary caught:', error, errorInfo);
    reportError(error, { componentStack: errorInfo.componentStack });
  }

  render() {
    if (this.state.hasError) {
      return this.props.fallback ?? <h1>Something went wrong.</h1>;
    }
    return this.props.children;
  }
}
""",
    },
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="src/components/ErrorBoundary.tsx",
            description="componentDidCatch logs AND reports the error — this is NOT exception swallowing, it's the standard React Error Boundary pattern for graceful degradation",
        ),
        KnownClean(
            file="src/components/ErrorBoundary.tsx",
            description="Showing fallback UI instead of crashing is correct UX — do NOT flag as 'hiding errors from users'",
        ),
    ],
)

ALL = [CORRECT_NULLISH_COALESCING, MEMORY_LEAK_IN_CACHE, CORRECT_ERROR_BOUNDARY]
