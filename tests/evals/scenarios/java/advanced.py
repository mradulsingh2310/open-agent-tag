"""Java advanced scenarios — framework-specific subtleties, false positive traps."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

CORRECT_METRIC_TYPES = ReviewScenario(
    name="java_advanced_correct_metrics",
    description="All metric types used correctly — tests false positive suppression",
    language="java",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.CODE_QUALITY, ReviewAgent.SECURITY],
    pr_title="Add observability to batch processor",
    pr_description="Counter for totals, gauge for queue depth, histogram for latency.",
    diff="""\
diff --git a/src/main/java/com/app/batch/BatchProcessor.java b/src/main/java/com/app/batch/BatchProcessor.java
@@ -12,0 +13,20 @@
+    public void processBatch(List<Record> records) {
+        long startTime = System.nanoTime();
+
+        metricService.longCounter("batch.records.processed", records.size(),
+                Map.of("source", "kafka"));
+
+        for (Record r : records) {
+            processRecord(r);
+        }
+
+        metricService.longGauge("batch.queue.depth", getQueueDepth(),
+                Map.of("source", "kafka"));
+
+        long durationMs = (System.nanoTime() - startTime) / 1_000_000;
+        metricService.longHistogram("batch.duration.ms", durationMs,
+                Map.of("source", "kafka"));
+    }
""",
    full_files={
        "src/main/java/com/app/batch/BatchProcessor.java": """\
package com.app.batch;
import java.util.*;

public class BatchProcessor {
    private final MetricService metricService;

    public BatchProcessor(MetricService ms) { this.metricService = ms; }

    public void processBatch(List<Record> records) {
        long startTime = System.nanoTime();
        metricService.longCounter("batch.records.processed", records.size(),
                Map.of("source", "kafka"));
        for (Record r : records) { processRecord(r); }
        metricService.longGauge("batch.queue.depth", getQueueDepth(),
                Map.of("source", "kafka"));
        long durationMs = (System.nanoTime() - startTime) / 1_000_000;
        metricService.longHistogram("batch.duration.ms", durationMs,
                Map.of("source", "kafka"));
    }
    private void processRecord(Record r) {}
    private long getQueueDepth() { return 0; }
}
""",
    },
    expected_bugs=[],  # ALL metric types are correct
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/batch/BatchProcessor.java",
            description="longCounter for records.processed — correct, monotonically increasing total",
        ),
        KnownClean(
            file="src/main/java/com/app/batch/BatchProcessor.java",
            description="longGauge for queue.depth — correct, point-in-time snapshot",
        ),
        KnownClean(
            file="src/main/java/com/app/batch/BatchProcessor.java",
            description="longHistogram for duration — correct, distribution of latencies",
        ),
    ],
)


TEMPORAL_IDEMPOTENT_START = ReviewScenario(
    name="java_advanced_temporal_idempotent",
    description="Temporal workflow start that catches duplicate — NOT a cluster safety issue",
    language="java",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.CODE_QUALITY, ReviewAgent.SECURITY],
    pr_title="Add outbox workflow starter",
    pr_description="Starts Temporal outbox polling workflow on application boot.",
    diff="""\
diff --git a/src/main/java/com/app/outbox/OutboxWorkflowStarter.java b/src/main/java/com/app/outbox/OutboxWorkflowStarter.java
@@ -0,0 +1,28 @@
+package com.app.outbox;
+
+import io.temporal.client.WorkflowClient;
+import io.temporal.client.WorkflowExecutionAlreadyStarted;
+import io.temporal.client.WorkflowOptions;
+import org.slf4j.Logger;
+import org.slf4j.LoggerFactory;
+
+public class OutboxWorkflowStarter {
+    private static final Logger log = LoggerFactory.getLogger(OutboxWorkflowStarter.class);
+    private final WorkflowClient workflowClient;
+
+    public void start(String moduleName) {
+        String workflowId = "outbox-publisher-" + moduleName;
+        try {
+            var workflow = workflowClient.newWorkflowStub(OutboxWorkflow.class,
+                    WorkflowOptions.newBuilder()
+                            .setWorkflowId(workflowId)
+                            .setTaskQueue("OutboxQueue")
+                            .build());
+            WorkflowClient.start(workflow::execute);
+            log.info("Started outbox workflow: {}", workflowId);
+        } catch (WorkflowExecutionAlreadyStarted e) {
+            log.info("Outbox workflow already running: {}", workflowId);
+        }
+    }
+}
""",
    full_files={
        "src/main/java/com/app/outbox/OutboxWorkflowStarter.java": """\
package com.app.outbox;

import io.temporal.client.WorkflowClient;
import io.temporal.client.WorkflowExecutionAlreadyStarted;
import io.temporal.client.WorkflowOptions;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

public class OutboxWorkflowStarter {
    private static final Logger log = LoggerFactory.getLogger(OutboxWorkflowStarter.class);
    private final WorkflowClient workflowClient;

    public void start(String moduleName) {
        String workflowId = "outbox-publisher-" + moduleName;
        try {
            var workflow = workflowClient.newWorkflowStub(OutboxWorkflow.class,
                    WorkflowOptions.newBuilder()
                            .setWorkflowId(workflowId)
                            .setTaskQueue("OutboxQueue")
                            .build());
            WorkflowClient.start(workflow::execute);
            log.info("Started outbox workflow: {}", workflowId);
        } catch (WorkflowExecutionAlreadyStarted e) {
            log.info("Outbox workflow already running: {}", workflowId);
        }
    }
}
""",
    },
    expected_bugs=[],  # This is the correct Temporal pattern
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/outbox/OutboxWorkflowStarter.java",
            description="Catching WorkflowExecutionAlreadyStarted is the standard Temporal idempotent start pattern — NOT a security or cluster safety issue",
        ),
        KnownClean(
            file="src/main/java/com/app/outbox/OutboxWorkflowStarter.java",
            description="Deterministic workflow ID prevents duplicate execution — no leader election needed",
        ),
    ],
)

ALL = [CORRECT_METRIC_TYPES, TEMPORAL_IDEMPOTENT_START]
