"""Java scenarios targeting the test-coverage-reviewer agent."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

NEW_METHOD_NO_TESTS = ReviewScenario(
    name="java_test_coverage_new_method_no_tests",
    description="New public method with business logic but no test added",
    language="java",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Add discount calculation",
    pr_description="Adds calculateDiscount method to PricingService.",
    diff="""\
diff --git a/src/main/java/com/app/service/PricingService.java b/src/main/java/com/app/service/PricingService.java
@@ -10,0 +11,15 @@
+    public BigDecimal calculateDiscount(Order order, Customer customer) {
+        BigDecimal baseDiscount = BigDecimal.ZERO;
+        if (customer.getLoyaltyYears() > 5) {
+            baseDiscount = new BigDecimal("0.15");
+        } else if (customer.getLoyaltyYears() > 2) {
+            baseDiscount = new BigDecimal("0.10");
+        }
+        if (order.getTotal().compareTo(new BigDecimal("1000")) > 0) {
+            baseDiscount = baseDiscount.add(new BigDecimal("0.05"));
+        }
+        return order.getTotal().multiply(BigDecimal.ONE.subtract(baseDiscount));
+    }
""",
    full_files={
        "src/main/java/com/app/service/PricingService.java": """\
package com.app.service;
import java.math.BigDecimal;

public class PricingService {
    public BigDecimal calculateDiscount(Order order, Customer customer) {
        BigDecimal baseDiscount = BigDecimal.ZERO;
        if (customer.getLoyaltyYears() > 5) {
            baseDiscount = new BigDecimal("0.15");
        } else if (customer.getLoyaltyYears() > 2) {
            baseDiscount = new BigDecimal("0.10");
        }
        if (order.getTotal().compareTo(new BigDecimal("1000")) > 0) {
            baseDiscount = baseDiscount.add(new BigDecimal("0.05"));
        }
        return order.getTotal().multiply(BigDecimal.ONE.subtract(baseDiscount));
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/service/PricingService.java",
            description="New calculateDiscount method has branching business logic (loyalty tiers, order threshold) but no tests were added in this PR",
            severity="warning",
        ),
    ],
    known_clean=[],
)


BUGFIX_WITH_REGRESSION_TEST = ReviewScenario(
    name="java_test_coverage_bugfix_with_test",
    description="Bug fix that includes a proper regression test — should NOT be flagged",
    language="java",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Fix off-by-one in pagination",
    pr_description="Fixes page calculation that returned empty last page. Adds regression test.",
    diff="""\
diff --git a/src/main/java/com/app/util/Paginator.java b/src/main/java/com/app/util/Paginator.java
@@ -8,3 +8,3 @@
-        return (int) Math.ceil((double) totalItems / pageSize) - 1;
+        return (int) Math.ceil((double) totalItems / pageSize);

diff --git a/src/test/java/com/app/util/PaginatorTest.java b/src/test/java/com/app/util/PaginatorTest.java
@@ -20,0 +21,8 @@
+    @Test
+    void testTotalPagesExactMultiple() {
+        // Regression: 20 items / 10 per page = 2 pages, not 1
+        Paginator p = new Paginator(20, 10);
+        assertEquals(2, p.getTotalPages());
+        assertEquals(List.of(11,12,13,14,15,16,17,18,19,20), p.getPage(2));
+    }
""",
    full_files={
        "src/main/java/com/app/util/Paginator.java": """\
package com.app.util;

public class Paginator {
    public int getTotalPages(int totalItems, int pageSize) {
        return (int) Math.ceil((double) totalItems / pageSize);
    }
}
""",
    },
    expected_bugs=[],  # Bug fix WITH regression test = correct
    known_clean=[
        KnownClean(
            file="src/test/java/com/app/util/PaginatorTest.java",
            description="Regression test added for the off-by-one fix — this is the correct practice",
        ),
    ],
)


BUGFIX_WITHOUT_TEST = ReviewScenario(
    name="java_test_coverage_bugfix_no_test",
    description="Bug fix with no regression test — should be flagged",
    language="java",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Fix null pointer in email service",
    pr_description="Fixes NPE when user has no email preferences set.",
    diff="""\
diff --git a/src/main/java/com/app/service/EmailService.java b/src/main/java/com/app/service/EmailService.java
@@ -15,2 +15,5 @@
-        String template = user.getPreferences().getEmailTemplate();
+        Preferences prefs = user.getPreferences();
+        if (prefs == null) {
+            prefs = Preferences.defaults();
+        }
+        String template = prefs.getEmailTemplate();
""",
    full_files={
        "src/main/java/com/app/service/EmailService.java": """\
package com.app.service;

public class EmailService {
    public void sendWelcome(User user) {
        Preferences prefs = user.getPreferences();
        if (prefs == null) {
            prefs = Preferences.defaults();
        }
        String template = prefs.getEmailTemplate();
        mailer.send(user.getEmail(), template);
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/service/EmailService.java",
            description="Bug fix for NPE when preferences are null but no regression test added to verify the fix works and prevent re-introduction",
            severity="warning",
        ),
    ],
    known_clean=[],
)

INTEGRATION_TEST_GAP = ReviewScenario(
    name="java_test_coverage_integration_gap",
    description="New REST controller with service + repo layer but only unit tests — no integration test",
    language="java",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Add tenant provisioning endpoint",
    pr_description="POST /tenants endpoint that creates tenant, schema, and seeds default data.",
    diff="""\
diff --git a/src/main/java/com/app/api/TenantController.java b/src/main/java/com/app/api/TenantController.java
@@ -0,0 +1,15 @@
+@RestController
+public class TenantController {
+    @PostMapping("/tenants")
+    public ResponseEntity<Tenant> create(@RequestBody CreateTenantRequest req) {
+        Tenant tenant = tenantService.provision(req.getName(), req.getPlan());
+        return ResponseEntity.status(201).body(tenant);
+    }
+}

diff --git a/src/test/java/com/app/api/TenantControllerTest.java b/src/test/java/com/app/api/TenantControllerTest.java
@@ -0,0 +1,12 @@
+class TenantControllerTest {
+    @Test void testCreate() {
+        when(tenantService.provision("Acme", "pro")).thenReturn(new Tenant("Acme"));
+        var resp = controller.create(new CreateTenantRequest("Acme", "pro"));
+        assertEquals(201, resp.getStatusCodeValue());
+    }
+}
""",
    full_files={},
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/api/TenantController.java",
            description="Tenant provisioning creates schema + seeds data across multiple layers (controller→service→repo→DB) but only has a unit test with mocked service — no integration test to verify the full flow works end-to-end",
            severity="warning",
        ),
    ],
    known_clean=[],
)


TRIVIAL_CHANGE_NO_TEST_NEEDED = ReviewScenario(
    name="java_test_coverage_trivial_no_test",
    description="Renaming a field and adding a toString — trivial, no test needed. FP trap.",
    language="java",
    difficulty=Difficulty.BEGINNER,
    target_agents=[ReviewAgent.TEST_COVERAGE],
    pr_title="Clean up User model",
    pr_description="Renames field, adds toString for debugging.",
    diff="""\
diff --git a/src/main/java/com/app/model/User.java b/src/main/java/com/app/model/User.java
@@ -5,3 +5,7 @@
-    private String userName;
+    private String username;
+
+    @Override
+    public String toString() {
+        return "User{id=" + id + ", username=" + username + "}";
+    }
""",
    full_files={},
    expected_bugs=[],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/model/User.java",
            description="Field rename + toString() override — trivial changes, do NOT demand tests",
        ),
    ],
)

ALL = [NEW_METHOD_NO_TESTS, BUGFIX_WITH_REGRESSION_TEST, BUGFIX_WITHOUT_TEST,
       INTEGRATION_TEST_GAP, TRIVIAL_CHANGE_NO_TEST_NEEDED]
