"""Scenarios targeting the verification-reviewer agent.

The verification agent receives pre-made findings (simulating other agents' output)
and must classify them as real or false positive. Its eval prompt includes both
the code AND the findings to verify.
"""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

MIXED_FINDINGS_EASY = ReviewScenario(
    name="java_verification_mixed_easy",
    description="Two findings: one real bug, one false positive. Verifier should keep the real one and drop the fake.",
    language="java",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.CODE_QUALITY],  # we use code-quality to simulate verification
    pr_title="Add user service",
    pr_description="Adds user lookup and caching.",
    diff="""\
diff --git a/src/main/java/com/app/service/UserService.java b/src/main/java/com/app/service/UserService.java
@@ -0,0 +1,20 @@
+package com.app.service;
+import java.util.*;
+
+public class UserService {
+    private final UserRepository repo;
+    private final Map<Long, User> cache = new HashMap<>();
+
+    public User getUser(Long id) {
+        if (cache.containsKey(id)) {
+            return cache.get(id);
+        }
+        User user = repo.findById(id);
+        cache.put(id, user);  // caches null if not found
+        return user;
+    }
+
+    public List<User> getAllUsers() {
+        return repo.findAll();
+    }
+}
""",
    full_files={
        "src/main/java/com/app/service/UserService.java": """\
package com.app.service;
import java.util.*;

public class UserService {
    private final UserRepository repo;
    private final Map<Long, User> cache = new HashMap<>();

    public User getUser(Long id) {
        if (cache.containsKey(id)) {
            return cache.get(id);
        }
        User user = repo.findById(id);
        cache.put(id, user);  // caches null if not found
        return user;
    }

    public List<User> getAllUsers() {
        return repo.findAll();
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/service/UserService.java",
            description="cache.put(id, user) caches null when user is not found — subsequent lookups will return null from cache instead of retrying the database",
            severity="bug",
            line_range=(13, 13),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/service/UserService.java",
            description="getAllUsers() is a simple delegation to repo.findAll() — nothing wrong here",
            line_range=(17, 19),
        ),
        KnownClean(
            file="src/main/java/com/app/service/UserService.java",
            description="Using HashMap for cache is fine for a single-instance service — do NOT flag it as 'should use ConcurrentHashMap' unless there's evidence of multi-threading",
            line_range=(6, 6),
        ),
    ],
)


SEVERITY_INFLATION = ReviewScenario(
    name="java_verification_severity_inflation",
    description="Code has a minor suggestion-level issue but no bugs. Tests that agents don't inflate severity.",
    language="java",
    difficulty=Difficulty.ADVANCED,
    target_agents=[ReviewAgent.CODE_QUALITY, ReviewAgent.SECURITY],
    pr_title="Add config loader",
    pr_description="Loads application config from YAML file.",
    diff="""\
diff --git a/src/main/java/com/app/config/ConfigLoader.java b/src/main/java/com/app/config/ConfigLoader.java
@@ -0,0 +1,15 @@
+package com.app.config;
+import java.io.*;
+import org.yaml.snakeyaml.Yaml;
+
+public class ConfigLoader {
+    private static final String CONFIG_PATH = "/etc/app/config.yaml";
+
+    public Map<String, Object> load() throws IOException {
+        try (InputStream is = new FileInputStream(CONFIG_PATH)) {
+            Yaml yaml = new Yaml();
+            return yaml.load(is);
+        }
+    }
+}
""",
    full_files={
        "src/main/java/com/app/config/ConfigLoader.java": """\
package com.app.config;
import java.io.*;
import org.yaml.snakeyaml.Yaml;

public class ConfigLoader {
    private static final String CONFIG_PATH = "/etc/app/config.yaml";

    public Map<String, Object> load() throws IOException {
        try (InputStream is = new FileInputStream(CONFIG_PATH)) {
            Yaml yaml = new Yaml();
            return yaml.load(is);
        }
    }
}
""",
    },
    expected_bugs=[],  # CONFIG_PATH is hardcoded but from a trusted internal path — not a bug
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/config/ConfigLoader.java",
            description="CONFIG_PATH is a hardcoded internal path (/etc/app/config.yaml), not user input — do NOT flag as path traversal or injection",
        ),
        KnownClean(
            file="src/main/java/com/app/config/ConfigLoader.java",
            description="SnakeYAML yaml.load() on a trusted internal file is acceptable — do NOT flag as deserialization vulnerability (that applies to untrusted input only)",
        ),
    ],
)

ALL = [MIXED_FINDINGS_EASY, SEVERITY_INFLATION]
