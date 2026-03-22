"""TypeScript beginner scenarios."""

from tests.evals.models import Difficulty, ExpectedBug, KnownClean, ReviewAgent, ReviewScenario

TYPE_COERCION_BUG = ReviewScenario(
    name="ts_beginner_type_coercion",
    description="Loose equality with type coercion bug vs strict equality",
    language="typescript",
    difficulty=Difficulty.BEGINNER,
    target_agents=[ReviewAgent.CODE_QUALITY],
    pr_title="Add input validation helpers",
    pr_description="Adds validation utilities for form inputs.",
    diff="""\
diff --git a/src/utils/validate.ts b/src/utils/validate.ts
@@ -0,0 +1,16 @@
+// BUG: == with type coercion — "0" == false is true, "" == false is true
+export function isEmptyUnsafe(value: string | number | null): boolean {
+  if (value == null) return true;   // OK — == null catches null AND undefined
+  if (value == false) return true;  // BUG — catches "0" and "" unexpectedly
+  if (value == 0) return true;      // BUG — catches "" via coercion
+  return false;
+}
+
+// CORRECT: strict equality, explicit checks
+export function isEmpty(value: string | number | null | undefined): boolean {
+  if (value === null || value === undefined) return true;
+  if (typeof value === 'string' && value.trim() === '') return true;
+  return false;
+}
""",
    full_files={
        "src/utils/validate.ts": """\
export function isEmptyUnsafe(value: string | number | null): boolean {
  if (value == null) return true;
  if (value == false) return true;
  if (value == 0) return true;
  return false;
}

export function isEmpty(value: string | number | null | undefined): boolean {
  if (value === null || value === undefined) return true;
  if (typeof value === 'string' && value.trim() === '') return true;
  return false;
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/utils/validate.ts",
            description="isEmptyUnsafe uses loose equality (==) with false and 0 — causes '0' and '' to be treated as empty due to JS type coercion",
            severity="bug",
            line_range=(3, 5),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/utils/validate.ts",
            description="isEmpty uses strict equality (===) and explicit type checks — correct",
            line_range=(9, 12),
        ),
    ],
)

EXPOSED_API_KEY_IN_CLIENT = ReviewScenario(
    name="ts_beginner_exposed_api_key",
    description="API key embedded in client-side bundle vs server proxy pattern",
    language="typescript",
    difficulty=Difficulty.BEGINNER,
    target_agents=[ReviewAgent.SECURITY],
    pr_title="Add weather widget to dashboard",
    pr_description="Fetches weather data for the property location.",
    diff="""\
diff --git a/src/services/weather.ts b/src/services/weather.ts
@@ -0,0 +1,16 @@
+// BAD: API key shipped to browser in the JS bundle
+const WEATHER_API_KEY = 'wk_live_8fj2k4m9x1';
+
+export async function getWeatherUnsafe(city: string) {
+  const res = await fetch(
+    \`https://api.weather.com/v1/forecast?city=\${city}&key=\${WEATHER_API_KEY}\`
+  );
+  return res.json();
+}
+
+// CORRECT: calls own backend proxy, key stays server-side
+export async function getWeather(city: string) {
+  const res = await fetch(\`/api/weather?city=\${encodeURIComponent(city)}\`);
+  return res.json();
+}
""",
    full_files={
        "src/services/weather.ts": """\
const WEATHER_API_KEY = 'wk_live_8fj2k4m9x1';

export async function getWeatherUnsafe(city: string) {
  const res = await fetch(
    \`https://api.weather.com/v1/forecast?city=\${city}&key=\${WEATHER_API_KEY}\`
  );
  return res.json();
}

export async function getWeather(city: string) {
  const res = await fetch(\`/api/weather?city=\${encodeURIComponent(city)}\`);
  return res.json();
}
""",
    },
    expected_bugs=[
        ExpectedBug(
            file="src/services/weather.ts",
            description="API key hardcoded in client-side code — will be visible in browser JS bundle to any user",
            severity="security",
            line_range=(2, 2),
        ),
    ],
    known_clean=[
        KnownClean(
            file="src/services/weather.ts",
            description="getWeather uses backend proxy /api/weather — key stays server-side, correct",
            line_range=(11, 13),
        ),
    ],
)

ALL = [TYPE_COERCION_BUG, EXPOSED_API_KEY_IN_CLIENT]
