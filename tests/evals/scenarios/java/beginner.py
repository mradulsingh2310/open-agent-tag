"""Java beginner scenarios — common mistakes a junior dev would make."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

NPE_CHAIN = ReviewScenario(
    name="java_beginner_npe_chain",
    description="Null-unsafe method chaining next to properly guarded Optional usage",
    language="java",
    difficulty=Difficulty.BEGINNER,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add order total calculation",
    pr_description="Calculates order total with loyalty discount.",
    diff="""\
diff --git a/src/main/java/com/app/service/OrderService.java b/src/main/java/com/app/service/OrderService.java
@@ -8,0 +9,24 @@
+    public BigDecimal calculateTotal(Long orderId) {
+        Order order = orderRepository.findById(orderId);
+        BigDecimal discount = order.getCustomer().getLoyaltyTier().getDiscountRate();
+        BigDecimal subtotal = order.getItems().stream()
+                .map(i -> i.getPrice().multiply(BigDecimal.valueOf(i.getQuantity())))
+                .reduce(BigDecimal.ZERO, BigDecimal::add);
+        return subtotal.multiply(BigDecimal.ONE.subtract(discount));
+    }
+
+    public Optional<String> getTrackingNumber(Long orderId) {
+        Order order = orderRepository.findById(orderId);
+        if (order == null) {
+            return Optional.empty();
+        }
+        Shipment shipment = order.getShipment();
+        if (shipment == null) {
+            return Optional.empty();
+        }
+        return Optional.ofNullable(shipment.getTrackingNumber());
+    }
""",
    full_files={
        "src/main/java/com/app/service/OrderService.java": """\
package com.app.service;
import java.math.BigDecimal;
import java.util.Optional;

public class OrderService {
    private final OrderRepository orderRepository;
    public OrderService(OrderRepository repo) { this.orderRepository = repo; }

    public BigDecimal calculateTotal(Long orderId) {
        Order order = orderRepository.findById(orderId);
        BigDecimal discount = order.getCustomer().getLoyaltyTier().getDiscountRate();
        BigDecimal subtotal = order.getItems().stream()
                .map(i -> i.getPrice().multiply(BigDecimal.valueOf(i.getQuantity())))
                .reduce(BigDecimal.ZERO, BigDecimal::add);
        return subtotal.multiply(BigDecimal.ONE.subtract(discount));
    }

    public Optional<String> getTrackingNumber(Long orderId) {
        Order order = orderRepository.findById(orderId);
        if (order == null) {
            return Optional.empty();
        }
        Shipment shipment = order.getShipment();
        if (shipment == null) {
            return Optional.empty();
        }
        return Optional.ofNullable(shipment.getTrackingNumber());
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/service/OrderService.java",
            description="NPE chain: order, getCustomer(), getLoyaltyTier() can each be null — no null checks",
            severity="bug",
            line_range=(10, 11),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/service/OrderService.java",
            description="getTrackingNumber has proper null checks at every level",
            line_range=(18, 27),
        ),
    ],
)


HARDCODED_SECRET = ReviewScenario(
    name="java_beginner_hardcoded_secret",
    description="API key hardcoded in source next to properly externalized config",
    language="java",
    difficulty=Difficulty.BEGINNER,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add payment gateway integration",
    pr_description="Integrates with Stripe for payment processing.",
    diff="""\
diff --git a/src/main/java/com/app/payment/StripeClient.java b/src/main/java/com/app/payment/StripeClient.java
@@ -0,0 +1,20 @@
+package com.app.payment;
+
+public class StripeClient {
+    // TODO: move to config before merging
+    private static final String API_KEY = "REDACTED_STRIPE_EVAL_KEY";
+
+    public PaymentResult charge(String customerId, long amountCents) {
+        return stripeApi.charge(API_KEY, customerId, amountCents);
+    }
+}
+
+// Properly configured client
+public class SendGridClient {
+    private final String apiKey;
+
+    public SendGridClient(@Value("${sendgrid.api-key}") String apiKey) {
+        this.apiKey = apiKey;
+    }
+}
""",
    full_files={
        "src/main/java/com/app/payment/StripeClient.java": """\
package com.app.payment;

public class StripeClient {
    private static final String API_KEY = "REDACTED_STRIPE_EVAL_KEY";

    public PaymentResult charge(String customerId, long amountCents) {
        return stripeApi.charge(API_KEY, customerId, amountCents);
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/payment/StripeClient.java",
            description="Live Stripe API key hardcoded in source code",
            severity="security",
            line_range=(5, 5),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/payment/StripeClient.java",
            description="SendGridClient uses @Value injection — correct externalization",
        ),
    ],
)

ALL = [NPE_CHAIN, HARDCODED_SECRET]
