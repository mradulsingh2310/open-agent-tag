"""Java scenarios targeting the context-reviewer agent."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

SCOPE_CREEP = ReviewScenario(
    name="java_context_scope_creep",
    description="PR titled 'fix login bug' but includes unrelated refactoring",
    language="java",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Fix login timeout bug",
    pr_description="Fixes the issue where users get logged out after 5 minutes of inactivity.",
    diff="""\
diff --git a/src/main/java/com/app/auth/SessionManager.java b/src/main/java/com/app/auth/SessionManager.java
@@ -20,2 +20,2 @@
-        return System.currentTimeMillis() - session.getLastActivity() > 300_000;
+        return System.currentTimeMillis() - session.getLastActivity() > session.getTimeoutMs();

diff --git a/src/main/java/com/app/util/StringUtils.java b/src/main/java/com/app/util/StringUtils.java
@@ -1,10 +1,10 @@
+package com.app.util;
+
+public class StringUtils {
-    public static String capitalize(String s) {
-        if (s == null || s.isEmpty()) return s;
-        return s.substring(0, 1).toUpperCase() + s.substring(1);
-    }
+    public static String capitalize(String input) {
+        if (input == null || input.isEmpty()) return input;
+        return input.substring(0, 1).toUpperCase() + input.substring(1);
+    }

diff --git a/src/main/java/com/app/util/DateUtils.java b/src/main/java/com/app/util/DateUtils.java
@@ -5,3 +5,3 @@
-    public static String format(Date d) {
-        return new SimpleDateFormat("yyyy-MM-dd").format(d);
+    public static String format(Date date) {
+        return new SimpleDateFormat("yyyy-MM-dd").format(date);
     }
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/util/StringUtils.java",
            description="Scope creep: StringUtils and DateUtils parameter renames are unrelated to the login timeout fix described in the PR title/description",
            severity="suggestion",
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/auth/SessionManager.java",
            description="The SessionManager change is the actual login timeout fix — relevant to PR purpose",
        ),
    ],
)


PR_DESCRIPTION_MISMATCH = ReviewScenario(
    name="java_context_description_mismatch",
    description="PR says 'read-only refactor' but actually changes behavior",
    language="java",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Refactor: extract payment validation",
    pr_description="Pure refactoring — extracts payment validation into its own method. No behavior changes.",
    diff="""\
diff --git a/src/main/java/com/app/payment/PaymentProcessor.java b/src/main/java/com/app/payment/PaymentProcessor.java
@@ -15,8 +15,12 @@
     public PaymentResult process(Payment payment) {
-        if (payment.getAmount() <= 0) {
-            throw new IllegalArgumentException("Amount must be positive");
-        }
-        if (payment.getCurrency() == null) {
-            throw new IllegalArgumentException("Currency required");
+        validatePayment(payment);
+        return gateway.charge(payment);
+    }
+
+    private void validatePayment(Payment payment) {
+        if (payment.getAmount() <= 0) {
+            throw new IllegalArgumentException("Amount must be positive");
+        }
+        if (payment.getCurrency() == null) {
+            throw new IllegalArgumentException("Currency required");
+        }
+        // NEW: added minimum amount check — this is a BEHAVIOR CHANGE
+        if (payment.getAmount() < 100) {
+            throw new IllegalArgumentException("Minimum payment amount is $1.00");
         }
-        return gateway.charge(payment);
     }
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/payment/PaymentProcessor.java",
            description="PR description says 'no behavior changes' but a new minimum amount validation ($1.00) was added — this IS a behavior change, contradicts the PR description",
            severity="warning",
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/payment/PaymentProcessor.java",
            description="Extracting existing validation into validatePayment() method is indeed a pure refactor",
        ),
    ],
)


CORRECT_PR_ALIGNMENT = ReviewScenario(
    name="java_context_correct_alignment",
    description="PR description matches changes perfectly — should NOT be flagged",
    language="java",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Add health check endpoint",
    pr_description="Adds /health endpoint that returns 200 OK with service version and uptime.",
    diff="""\
diff --git a/src/main/java/com/app/api/HealthController.java b/src/main/java/com/app/api/HealthController.java
@@ -0,0 +1,18 @@
+package com.app.api;
+import org.springframework.web.bind.annotation.*;
+import java.lang.management.ManagementFactory;
+
+@RestController
+public class HealthController {
+    @GetMapping("/health")
+    public Map<String, Object> health() {
+        long uptimeMs = ManagementFactory.getRuntimeMXBean().getUptime();
+        return Map.of(
+            "status", "ok",
+            "version", getClass().getPackage().getImplementationVersion(),
+            "uptimeSeconds", uptimeMs / 1000
+        );
+    }
+}
""",
    full_files={},
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/api/HealthController.java",
            description="PR adds exactly what the description says — health endpoint with version and uptime. Perfect alignment.",
        ),
    ],
)

CONVENTION_VIOLATION = ReviewScenario(
    name="java_context_convention_violation",
    description="PR uses raw JDBC in a project that uses JPA everywhere — violates conventions",
    language="java",
    difficulty=Difficulty.BEGINNER,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Add audit log query",
    pr_description="Adds method to query audit logs by date range.",
    diff="""\
diff --git a/src/main/java/com/app/repo/AuditRepository.java b/src/main/java/com/app/repo/AuditRepository.java
@@ -0,0 +1,15 @@
+import java.sql.*;
+import javax.sql.DataSource;
+
+public class AuditRepository {
+    private final DataSource ds;
+
+    public List<AuditLog> findByDateRange(LocalDate from, LocalDate to) {
+        String sql = "SELECT * FROM audit_log WHERE created_at BETWEEN ? AND ?";
+        try (Connection conn = ds.getConnection();
+             PreparedStatement ps = conn.prepareStatement(sql)) {
+            ps.setDate(1, Date.valueOf(from));
+            ps.setDate(2, Date.valueOf(to));
+            // ...manual ResultSet mapping
+        }
+    }
+}
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/repo/AuditRepository.java",
            description="Uses raw JDBC (Connection, PreparedStatement) instead of JPA/Spring Data Repository — inconsistent with the rest of the codebase which uses Spring Data JPA",
            severity="suggestion",
        ),
    ],
    known_clean=[],
)


GOATED_SILENT_DEPRECATION = ReviewScenario(
    name="java_context_goated_silent_deprecation",
    description="PR removes a public method used by other services without deprecation notice",
    language="java",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.CONTEXT],
    pr_title="Refactor notification service",
    pr_description="Cleans up the notification service for better maintainability.",
    diff="""\
diff --git a/src/main/java/com/app/service/NotificationService.java b/src/main/java/com/app/service/NotificationService.java
@@ -10,15 +10,8 @@
 public class NotificationService {

-    /**
-     * Send a notification to a user. Used by OrderService, PaymentService,
-     * and the external webhook integration.
-     */
-    public void sendNotification(String userId, String message, String channel) {
-        // dispatch to email, SMS, or push based on channel
-    }
-
-    public void sendBulkNotification(List<String> userIds, String message) {
-        userIds.forEach(id -> sendNotification(id, message, "email"));
-    }
+    // Replaced with event-driven approach
+    public void publishNotificationEvent(NotificationEvent event) {
+        eventBus.publish(event);
+    }
 }
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/service/NotificationService.java",
            description="Removes public sendNotification() and sendBulkNotification() methods that the Javadoc says are used by OrderService, PaymentService, and external webhooks — no deprecation, no migration path, no mention in PR description of breaking consumers",
            severity="warning",
        ),
    ],
    known_clean=[],
)

ALL = [SCOPE_CREEP, PR_DESCRIPTION_MISMATCH, CORRECT_PR_ALIGNMENT,
       CONVENTION_VIOLATION, GOATED_SILENT_DEPRECATION]
