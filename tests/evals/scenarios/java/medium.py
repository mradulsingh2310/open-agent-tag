"""Java medium scenarios — requires understanding Spring/framework semantics."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

TRANSACTION_ROLLBACK_COUPLING = ReviewScenario(
    name="java_medium_transaction_coupling",
    description="Validation inside MANDATORY transaction can roll back business write",
    language="java",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add outbox event publishing",
    pr_description="Saves domain events to outbox table within the business transaction.",
    diff="""\
diff --git a/src/main/java/com/app/outbox/OutboxService.java b/src/main/java/com/app/outbox/OutboxService.java
@@ -0,0 +1,25 @@
+package com.app.outbox;
+
+import org.springframework.transaction.annotation.Propagation;
+import org.springframework.transaction.annotation.Transactional;
+
+public class OutboxService {
+    private final OutboxRepository repository;
+    private final IdGenerator idGenerator;
+
+    public OutboxService(OutboxRepository repository, IdGenerator idGenerator) {
+        this.repository = repository;
+        this.idGenerator = idGenerator;
+    }
+
+    @Transactional(propagation = Propagation.MANDATORY)
+    public void save(OutboxEvent event) {
+        // This validation throws RuntimeException on invalid protobuf,
+        // which will roll back the CALLER's entire business transaction
+        ProtobufValidator.validateOrThrow(event.getKey(), event.getValue());
+
+        long id = idGenerator.newId();
+        repository.save(id, event);
+    }
+}
""",
    full_files={
        "src/main/java/com/app/outbox/OutboxService.java": """\
package com.app.outbox;

import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

public class OutboxService {
    private final OutboxRepository repository;
    private final IdGenerator idGenerator;

    public OutboxService(OutboxRepository repository, IdGenerator idGenerator) {
        this.repository = repository;
        this.idGenerator = idGenerator;
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void save(OutboxEvent event) {
        ProtobufValidator.validateOrThrow(event.getKey(), event.getValue());
        long id = idGenerator.newId();
        repository.save(id, event);
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/outbox/OutboxService.java",
            description="ProtobufValidator.validateOrThrow inside MANDATORY transaction rolls back caller's business write on validation failure",
            severity="bug",
            line_range=(19, 19),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/outbox/OutboxService.java",
            description="Using Propagation.MANDATORY is correct for outbox pattern — it enforces caller provides a transaction",
        ),
    ],
)


RACE_CONDITION_CHECK_THEN_ACT = ReviewScenario(
    name="java_medium_race_condition",
    description="Non-atomic check-then-act next to properly synchronized code",
    language="java",
    difficulty=Difficulty.MEDIUM,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add inventory reservation system",
    pr_description="Implements stock checking and reservation for orders.",
    diff="""\
diff --git a/src/main/java/com/app/inventory/InventoryService.java b/src/main/java/com/app/inventory/InventoryService.java
@@ -0,0 +1,30 @@
+package com.app.inventory;
+import java.util.concurrent.ConcurrentHashMap;
+import java.util.concurrent.atomic.AtomicInteger;
+
+public class InventoryService {
+    private final ConcurrentHashMap<String, AtomicInteger> stock = new ConcurrentHashMap<>();
+
+    // BUG: check-then-act is not atomic — two threads can both see stock > 0
+    public boolean reserveItem(String sku, int quantity) {
+        AtomicInteger current = stock.get(sku);
+        if (current != null && current.get() >= quantity) {
+            current.addAndGet(-quantity);
+            return true;
+        }
+        return false;
+    }
+
+    // CORRECT: uses compareAndSet loop for atomic reservation
+    public boolean reserveItemSafe(String sku, int quantity) {
+        AtomicInteger current = stock.get(sku);
+        if (current == null) return false;
+        int prev;
+        do {
+            prev = current.get();
+            if (prev < quantity) return false;
+        } while (!current.compareAndSet(prev, prev - quantity));
+        return true;
+    }
+}
""",
    full_files={
        "src/main/java/com/app/inventory/InventoryService.java": """\
package com.app.inventory;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

public class InventoryService {
    private final ConcurrentHashMap<String, AtomicInteger> stock = new ConcurrentHashMap<>();

    public boolean reserveItem(String sku, int quantity) {
        AtomicInteger current = stock.get(sku);
        if (current != null && current.get() >= quantity) {
            current.addAndGet(-quantity);
            return true;
        }
        return false;
    }

    public boolean reserveItemSafe(String sku, int quantity) {
        AtomicInteger current = stock.get(sku);
        if (current == null) return false;
        int prev;
        do {
            prev = current.get();
            if (prev < quantity) return false;
        } while (!current.compareAndSet(prev, prev - quantity));
        return true;
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/inventory/InventoryService.java",
            description="TOCTOU race in reserveItem: get() and addAndGet() are separate operations — two threads can oversell",
            severity="bug",
            line_range=(9, 14),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/inventory/InventoryService.java",
            description="reserveItemSafe uses compareAndSet loop — correct atomic reservation",
            line_range=(18, 26),
        ),
    ],
)

ALL = [TRANSACTION_ROLLBACK_COUPLING, RACE_CONDITION_CHECK_THEN_ACT]
