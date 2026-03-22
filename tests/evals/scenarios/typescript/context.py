"""TypeScript scenarios targeting the context-reviewer agent."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

BREAKING_API_CHANGE = ReviewScenario(
    name="ts_context_breaking_api",
    description="Removes a required prop from a shared component — breaking change not mentioned in PR",
    language="typescript",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Simplify Button component",
    pr_description="Cleans up the Button component interface.",
    diff="""\
diff --git a/src/components/Button.tsx b/src/components/Button.tsx
@@ -1,8 +1,7 @@
 interface ButtonProps {
   label: string;
-  variant: 'primary' | 'secondary' | 'danger';
   onClick: () => void;
+  variant?: 'primary' | 'secondary';
   disabled?: boolean;
 }

-export function Button({ label, variant, onClick, disabled }: ButtonProps) {
+export function Button({ label, variant = 'primary', onClick, disabled }: ButtonProps) {
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="src/components/Button.tsx",
            description="Breaking change: 'variant' prop changed from required to optional AND 'danger' value removed. All existing callers passing variant='danger' will break. PR description says 'cleans up' but doesn't mention this breaking change.",
            severity="warning",
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/components/Button.tsx",
            description="Adding a default value for variant ('primary') is a fine pattern in itself",
        ),
    ],
)


WELL_SCOPED_PR = ReviewScenario(
    name="ts_context_well_scoped",
    description="PR adds exactly one feature, all changes are related — should NOT be flagged",
    language="typescript",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Add dark mode toggle",
    pr_description="Adds a theme toggle button to the navbar and persists the preference in localStorage.",
    diff="""\
diff --git a/src/components/ThemeToggle.tsx b/src/components/ThemeToggle.tsx
@@ -0,0 +1,12 @@
+import { useTheme } from '../hooks/useTheme';
+
+export function ThemeToggle() {
+  const { theme, toggleTheme } = useTheme();
+  return <button onClick={toggleTheme}>{theme === 'dark' ? 'Light' : 'Dark'}</button>;
+}

diff --git a/src/hooks/useTheme.ts b/src/hooks/useTheme.ts
@@ -0,0 +1,15 @@
+import { useState, useEffect } from 'react';
+
+export function useTheme() {
+  const [theme, setTheme] = useState(() => localStorage.getItem('theme') || 'light');
+  const toggleTheme = () => setTheme(t => t === 'dark' ? 'light' : 'dark');
+  useEffect(() => { localStorage.setItem('theme', theme); }, [theme]);
+  return { theme, toggleTheme };
+}

diff --git a/src/components/Navbar.tsx b/src/components/Navbar.tsx
@@ -8,0 +9,2 @@
+        <ThemeToggle />
""",
    full_files={},
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="src/components/ThemeToggle.tsx",
            description="Component, hook, and navbar integration are all for the same feature — well-scoped PR",
        ),
    ],
)

ALL = [BREAKING_API_CHANGE, WELL_SCOPED_PR]
