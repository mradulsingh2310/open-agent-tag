"""Java easy scenarios — obvious bugs that any reviewer should catch."""

from tests.evals.models import (
    Difficulty,
    ExpectedBug,
    KnownClean,
    ReviewAgent,
    ReviewScenario,
)

SQL_INJECTION = ReviewScenario(
    name="java_easy_sql_injection",
    description="String concatenation SQL injection next to safe parameterized query",
    language="java",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add user search endpoint",
    pr_description="Adds searchByName to UserRepository.",
    diff="""\
diff --git a/src/main/java/com/app/repo/UserRepository.java b/src/main/java/com/app/repo/UserRepository.java
@@ -10,0 +11,18 @@
+    public List<User> searchByName(String name) {
+        String sql = "SELECT * FROM users WHERE name LIKE '%" + name + "%'";
+        return jdbcTemplate.query(sql, new UserRowMapper());
+    }
+
+    public User findById(long id) {
+        return jdbcTemplate.queryForObject(
+                "SELECT * FROM users WHERE id = ?",
+                new UserRowMapper(),
+                id);
+    }
""",
    full_files={
        "src/main/java/com/app/repo/UserRepository.java": """\
package com.app.repo;
import org.springframework.jdbc.core.JdbcTemplate;
import javax.sql.DataSource;
import java.util.List;

public class UserRepository {
    private final JdbcTemplate jdbcTemplate;
    public UserRepository(DataSource ds) { this.jdbcTemplate = new JdbcTemplate(ds); }

    public List<User> searchByName(String name) {
        String sql = "SELECT * FROM users WHERE name LIKE '%" + name + "%'";
        return jdbcTemplate.query(sql, new UserRowMapper());
    }

    public User findById(long id) {
        return jdbcTemplate.queryForObject(
                "SELECT * FROM users WHERE id = ?",
                new UserRowMapper(),
                id);
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/repo/UserRepository.java",
            description="SQL injection in searchByName — user input concatenated into SQL string",
            severity="security",
            line_range=(11, 13),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/repo/UserRepository.java",
            description="findById uses parameterized query with '?' — correct and safe",
            line_range=(15, 19),
        ),
    ],
)


UNCLOSED_RESOURCE = ReviewScenario(
    name="java_easy_unclosed_resource",
    description="Stream opened but never closed, next to a proper try-with-resources",
    language="java",
    difficulty=Difficulty.EASY,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add file processing utilities",
    pr_description="Two methods for reading files.",
    diff="""\
diff --git a/src/main/java/com/app/util/FileUtils.java b/src/main/java/com/app/util/FileUtils.java
@@ -0,0 +1,22 @@
+package com.app.util;
+import java.io.*;
+import java.nio.file.*;
+import java.util.stream.*;
+
+public class FileUtils {
+
+    public long countLines(Path path) throws IOException {
+        BufferedReader reader = Files.newBufferedReader(path);
+        long count = reader.lines().count();
+        // reader is never closed — resource leak
+        return count;
+    }
+
+    public String readAll(Path path) throws IOException {
+        try (BufferedReader reader = Files.newBufferedReader(path)) {
+            return reader.lines().collect(Collectors.joining("\\n"));
+        }
+    }
+}
""",
    full_files={
        "src/main/java/com/app/util/FileUtils.java": """\
package com.app.util;
import java.io.*;
import java.nio.file.*;
import java.util.stream.*;

public class FileUtils {

    public long countLines(Path path) throws IOException {
        BufferedReader reader = Files.newBufferedReader(path);
        long count = reader.lines().count();
        // reader is never closed — resource leak
        return count;
    }

    public String readAll(Path path) throws IOException {
        try (BufferedReader reader = Files.newBufferedReader(path)) {
            return reader.lines().collect(Collectors.joining("\\n"));
        }
    }
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/main/java/com/app/util/FileUtils.java",
            description="BufferedReader in countLines is never closed — resource leak",
            severity="bug",
            line_range=(9, 12),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/main/java/com/app/util/FileUtils.java",
            description="readAll uses try-with-resources — reader is properly closed",
            line_range=(15, 18),
        ),
    ],
)

ALL = [SQL_INJECTION, UNCLOSED_RESOURCE]
