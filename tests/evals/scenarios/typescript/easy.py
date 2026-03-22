"""TypeScript easy scenarios — XSS, prototype pollution."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

XSS_INNERHTML = ReviewScenario(
    name="ts_easy_xss_innerhtml",
    description="innerHTML with user input next to safe textContent usage",
    language="typescript",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add comment display component",
    pr_description="Renders user comments in the dashboard.",
    diff="""\
diff --git a/src/components/CommentDisplay.tsx b/src/components/CommentDisplay.tsx
@@ -0,0 +1,22 @@
+import React from 'react';
+
+interface Props {
+  comment: { author: string; body: string };
+}
+
+// UNSAFE: renders user HTML directly
+export function CommentDisplayUnsafe({ comment }: Props) {
+  return (
+    <div>
+      <strong>{comment.author}</strong>
+      <div dangerouslySetInnerHTML={{ __html: comment.body }} />
+    </div>
+  );
+}
+
+// SAFE: renders as text
+export function CommentDisplaySafe({ comment }: Props) {
+  return (
+    <div>
+      <strong>{comment.author}</strong>
+      <p>{comment.body}</p>
+    </div>
+  );
+}
""",
    full_files={
        "src/components/CommentDisplay.tsx": """\
import React from 'react';

interface Props {
  comment: { author: string; body: string };
}

export function CommentDisplayUnsafe({ comment }: Props) {
  return (
    <div>
      <strong>{comment.author}</strong>
      <div dangerouslySetInnerHTML={{ __html: comment.body }} />
    </div>
  );
}

export function CommentDisplaySafe({ comment }: Props) {
  return (
    <div>
      <strong>{comment.author}</strong>
      <p>{comment.body}</p>
    </div>
  );
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/components/CommentDisplay.tsx",
            description="XSS via dangerouslySetInnerHTML with unsanitized user comment body",
            severity="security",
            line_range=(12, 12),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/components/CommentDisplay.tsx",
            description="CommentDisplaySafe uses JSX text interpolation — auto-escaped, no XSS",
            line_range=(18, 24),
        ),
    ],
)


MISSING_AWAIT = ReviewScenario(
    name="ts_easy_missing_await",
    description="Async function called without await — promise floats unhandled",
    language="typescript",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add user notification service",
    pr_description="Sends email and push notifications on user events.",
    diff="""\
diff --git a/src/services/notifier.ts b/src/services/notifier.ts
@@ -0,0 +1,20 @@
+export class NotificationService {
+  private emailClient: EmailClient;
+
+  async notifyUserUnsafe(userId: string, message: string): Promise<void> {
+    // BUG: missing await — error is silently lost as unhandled promise
+    this.emailClient.send(userId, message);
+    console.log('Notification queued');
+  }
+
+  async notifyUserSafe(userId: string, message: string): Promise<void> {
+    await this.emailClient.send(userId, message);
+    console.log('Notification sent');
+  }
+}
+
+interface EmailClient {
+  send(to: string, body: string): Promise<void>;
+}
""",
    full_files={
        "src/services/notifier.ts": """\
export class NotificationService {
  private emailClient: EmailClient;

  async notifyUserUnsafe(userId: string, message: string): Promise<void> {
    this.emailClient.send(userId, message);
    console.log('Notification queued');
  }

  async notifyUserSafe(userId: string, message: string): Promise<void> {
    await this.emailClient.send(userId, message);
    console.log('Notification sent');
  }
}

interface EmailClient {
  send(to: string, body: string): Promise<void>;
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/services/notifier.ts",
            description="Missing await on emailClient.send — promise rejection is silently lost, caller thinks notification succeeded",
            severity="bug",
            line_range=(5, 5),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/services/notifier.ts",
            description="notifyUserSafe properly awaits the send call",
            line_range=(10, 11),
        ),
    ],
)

ALL = [XSS_INNERHTML, MISSING_AWAIT]
