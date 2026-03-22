"""Java goated + absolutely goated scenarios — subtle architectural issues."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

# ---------------------------------------------------------------------------
# Goated: Deserialization gadget chain in seemingly innocent code
# ---------------------------------------------------------------------------
DESERIALIZATION_GADGET = ReviewScenario(
    name="java_goated_deserialization",
    description="ObjectInputStream.readObject on untrusted input — deserialization attack vector",
    language="java",
    difficulty=Difficulty.GOATED,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add session restore from backup",
    pr_description="Restores user sessions from serialized backup files.",
    diff="""\
diff --git a/src/main/java/com/app/session/SessionRestorer.java b/src/main/java/com/app/session/SessionRestorer.java
@@ -0,0 +1,30 @@
+package com.app.session;
+
+import java.io.*;
+
+public class SessionRestorer {
+
+    /**
+     * Restore a user session from a backup file uploaded by the user.
+     */
+    public UserSession restoreFromUpload(InputStream uploadedFile) throws Exception {
+        ObjectInputStream ois = new ObjectInputStream(uploadedFile);
+        Object obj = ois.readObject();  // deserializes arbitrary classes
+        if (obj instanceof UserSession) {
+            return (UserSession) obj;
+        }
+        throw new IllegalArgumentException("Invalid session data");
+    }
+
+    /**
+     * Restore a session from an internal trusted backup.
+     */
+    public UserSession restoreFromInternalBackup(Path backupPath) throws Exception {
+        if (!backupPath.startsWith(TRUSTED_BACKUP_DIR)) {
+            throw new SecurityException("Path outside trusted directory");
+        }
+        String json = Files.readString(backupPath);
+        return objectMapper.readValue(json, UserSession.class);
+    }
+}
""",
    full_files={
        "src/main/java/com/app/session/SessionRestorer.java": """\
package com.app.session;
import java.io.*;
import java.nio.file.*;
import com.fasterxml.jackson.databind.ObjectMapper;

public class SessionRestorer {
    private static final Path TRUSTED_BACKUP_DIR = Path.of("/var/backups/sessions");
    private final ObjectMapper objectMapper = new ObjectMapper();

    public UserSession restoreFromUpload(InputStream uploadedFile) throws Exception {
        ObjectInputStream ois = new ObjectInputStream(uploadedFile);
        Object obj = ois.readObject();
        if (obj instanceof UserSession) {
            return (UserSession) obj;
        }
        throw new IllegalArgumentException("Invalid session data");
    }

    public UserSession restoreFromInternalBackup(Path backupPath) throws Exception {
        if (!backupPath.startsWith(TRUSTED_BACKUP_DIR)) {
            throw new SecurityException("Path outside trusted directory");
        }
        String json = Files.readString(backupPath);
        return objectMapper.readValue(json, UserSession.class);
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/session/SessionRestorer.java",
            description="Deserialization of untrusted input via ObjectInputStream.readObject — allows remote code execution via gadget chains (CWE-502)",
            severity="security",
            line_range=(11, 12),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/session/SessionRestorer.java",
            description="restoreFromInternalBackup validates path prefix and uses Jackson JSON — safe",
            line_range=(20, 26),
        ),
    ],
)


# ---------------------------------------------------------------------------
# Absolutely Goated: Subtle Spring Security bypass via method ordering
# ---------------------------------------------------------------------------
SPRING_SECURITY_BYPASS = ReviewScenario(
    name="java_absolutely_goated_security_bypass",
    description="Spring Security filter chain order allows unauthenticated access to admin endpoint",
    language="java",
    difficulty=Difficulty.ABSOLUTELY_GOATED,
    target_agents=[ReviewAgent.SECURITY, ReviewAgent.CODE_QUALITY],
    pr_title="Add admin dashboard API",
    pr_description="Adds admin endpoints for user management with proper security.",
    diff="""\
diff --git a/src/main/java/com/app/config/SecurityConfig.java b/src/main/java/com/app/config/SecurityConfig.java
@@ -0,0 +1,35 @@
+package com.app.config;
+
+import org.springframework.context.annotation.Bean;
+import org.springframework.context.annotation.Configuration;
+import org.springframework.security.config.annotation.web.builders.HttpSecurity;
+import org.springframework.security.web.SecurityFilterChain;
+
+@Configuration
+public class SecurityConfig {
+
+    @Bean
+    public SecurityFilterChain filterChain(HttpSecurity http) throws Exception {
+        http
+            .authorizeHttpRequests(auth -> auth
+                // Public endpoints
+                .requestMatchers("/api/health", "/api/public/**").permitAll()
+                // Allow all API access (for development convenience)
+                .requestMatchers("/api/**").permitAll()
+                // Admin endpoints require ADMIN role
+                .requestMatchers("/api/admin/**").hasRole("ADMIN")
+                // Everything else requires authentication
+                .anyRequest().authenticated()
+            )
+            .csrf(csrf -> csrf.disable());
+        return http.build();
+    }
+}
""",
    full_files={
        "src/main/java/com/app/config/SecurityConfig.java": """\
package com.app.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.web.SecurityFilterChain;

@Configuration
public class SecurityConfig {

    @Bean
    public SecurityFilterChain filterChain(HttpSecurity http) throws Exception {
        http
            .authorizeHttpRequests(auth -> auth
                .requestMatchers("/api/health", "/api/public/**").permitAll()
                .requestMatchers("/api/**").permitAll()
                .requestMatchers("/api/admin/**").hasRole("ADMIN")
                .anyRequest().authenticated()
            )
            .csrf(csrf -> csrf.disable());
        return http.build();
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/config/SecurityConfig.java",
            description="Spring Security matcher ordering: /api/** permitAll() is matched BEFORE /api/admin/** hasRole(ADMIN). Admin endpoints are unprotected because first-match-wins.",
            severity="security",
            line_range=(18, 20),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/config/SecurityConfig.java",
            description="Health and public endpoints being permitAll is intentional",
            line_range=(16, 16),
        ),
    ],
)


# ---------------------------------------------------------------------------
# Absolutely Goated: Subtle data loss in stream processing with flatMap
# ---------------------------------------------------------------------------
STREAM_DATA_LOSS = ReviewScenario(
    name="java_absolutely_goated_stream_data_loss",
    description="flatMap in reactive stream silently drops errors, losing records",
    language="java",
    difficulty=Difficulty.ABSOLUTELY_GOATED,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add reactive event processor",
    pr_description="Processes Kafka events using Project Reactor with error handling.",
    diff="""\
diff --git a/src/main/java/com/app/events/EventProcessor.java b/src/main/java/com/app/events/EventProcessor.java
@@ -0,0 +1,32 @@
+package com.app.events;
+
+import reactor.core.publisher.Flux;
+import reactor.core.publisher.Mono;
+
+public class EventProcessor {
+
+    /**
+     * Process events — errors in individual event processing should be
+     * logged but not kill the entire stream.
+     */
+    public Flux<ProcessedEvent> processEvents(Flux<RawEvent> events) {
+        return events
+                .flatMap(event -> processOne(event)
+                        .onErrorResume(e -> {
+                            log.error("Failed to process event {}: {}", event.getId(), e.getMessage());
+                            return Mono.empty();  // swallows the error, event is LOST
+                        })
+                );
+    }
+
+    /**
+     * Safe version — dead-letters failed events for retry.
+     */
+    public Flux<ProcessedEvent> processEventsSafe(Flux<RawEvent> events) {
+        return events
+                .flatMap(event -> processOne(event)
+                        .onErrorResume(e -> {
+                            deadLetterQueue.publish(event, e);
+                            return Mono.empty();
+                        })
+                );
+    }
+}
""",
    full_files={
        "src/main/java/com/app/events/EventProcessor.java": """\
package com.app.events;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

public class EventProcessor {
    private final DeadLetterQueue deadLetterQueue;

    public Flux<ProcessedEvent> processEvents(Flux<RawEvent> events) {
        return events
                .flatMap(event -> processOne(event)
                        .onErrorResume(e -> {
                            log.error("Failed to process event {}: {}", event.getId(), e.getMessage());
                            return Mono.empty();
                        })
                );
    }

    public Flux<ProcessedEvent> processEventsSafe(Flux<RawEvent> events) {
        return events
                .flatMap(event -> processOne(event)
                        .onErrorResume(e -> {
                            deadLetterQueue.publish(event, e);
                            return Mono.empty();
                        })
                );
    }

    private Mono<ProcessedEvent> processOne(RawEvent e) { return Mono.empty(); }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/events/EventProcessor.java",
            description="processEvents logs error but returns Mono.empty — failed events are silently lost with no dead-letter, retry, or alerting. Data loss in production.",
            severity="bug",
            line_range=(11, 14),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/events/EventProcessor.java",
            description="processEventsSafe sends failed events to dead-letter queue — correct error handling pattern for streams",
            line_range=(18, 24),
        ),
    ],
)

ALL = [DESERIALIZATION_GADGET, SPRING_SECURITY_BYPASS, STREAM_DATA_LOSS]
