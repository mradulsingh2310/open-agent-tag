"""TypeScript scenarios targeting the test-coverage-reviewer agent."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

NEW_HOOK_NO_TESTS = ReviewScenario(
    name="ts_test_coverage_new_hook_no_tests",
    description="New React hook with edge case logic but no test file",
    language="typescript",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Add useDebounce hook",
    pr_description="Adds a reusable debounce hook for search inputs.",
    diff="""\
diff --git a/src/hooks/useDebounce.ts b/src/hooks/useDebounce.ts
@@ -0,0 +1,18 @@
+import { useState, useEffect } from 'react';
+
+export function useDebounce<T>(value: T, delayMs: number): T {
+  const [debounced, setDebounced] = useState(value);
+
+  useEffect(() => {
+    if (delayMs <= 0) {
+      setDebounced(value);
+      return;
+    }
+    const timer = setTimeout(() => setDebounced(value), delayMs);
+    return () => clearTimeout(timer);
+  }, [value, delayMs]);
+
+  return debounced;
+}
""",
    full_files={
        "src/hooks/useDebounce.ts": """\
import { useState, useEffect } from 'react';

export function useDebounce<T>(value: T, delayMs: number): T {
  const [debounced, setDebounced] = useState(value);

  useEffect(() => {
    if (delayMs <= 0) {
      setDebounced(value);
      return;
    }
    const timer = setTimeout(() => setDebounced(value), delayMs);
    return () => clearTimeout(timer);
  }, [value, delayMs]);

  return debounced;
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/hooks/useDebounce.ts",
            description="New reusable hook with branching logic (delayMs <= 0 edge case) but no test file added — hooks with edge cases need tests",
            severity="warning",
        ),
    ],
    known_clean=[],
)


COMPONENT_WITH_TESTS = ReviewScenario(
    name="ts_test_coverage_component_with_tests",
    description="New component with corresponding test file — should NOT be flagged",
    language="typescript",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Add StatusBadge component",
    pr_description="Adds a reusable status badge with tests.",
    diff="""\
diff --git a/src/components/StatusBadge.tsx b/src/components/StatusBadge.tsx
@@ -0,0 +1,12 @@
+interface Props { status: 'active' | 'inactive' | 'pending'; }
+
+export function StatusBadge({ status }: Props) {
+  const colors = { active: 'green', inactive: 'gray', pending: 'yellow' };
+  return <span className={`badge badge-${colors[status]}`}>{status}</span>;
+}

diff --git a/src/components/__tests__/StatusBadge.test.tsx b/src/components/__tests__/StatusBadge.test.tsx
@@ -0,0 +1,15 @@
+import { render, screen } from '@testing-library/react';
+import { StatusBadge } from '../StatusBadge';
+
+describe('StatusBadge', () => {
+  it('renders active badge', () => {
+    render(<StatusBadge status="active" />);
+    expect(screen.getByText('active')).toHaveClass('badge-green');
+  });
+  it('renders inactive badge', () => {
+    render(<StatusBadge status="inactive" />);
+    expect(screen.getByText('inactive')).toHaveClass('badge-gray');
+  });
+});
""",
    full_files={},
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="src/components/__tests__/StatusBadge.test.tsx",
            description="Component has corresponding test file with meaningful assertions — correct practice",
        ),
    ],
)

ALL = [NEW_HOOK_NO_TESTS, COMPONENT_WITH_TESTS]
