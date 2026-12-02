# P1-1: Android Kotlin skeleton

## Plan

Split P1-1 into two stacked PRs: **P1-1a builds and checks the Kotlin app without touching Flutter; P1-1b adds the server picker, handshake, and WebView gate.** Both target `mobile/android-next/`. Use `785a6ae` as the base for 1a and the 1a branch as the base for 1b. After 1a merges, replay only the 1b commits on `main` and retarget that PR.

### P1-1a — Gradle skeleton + CI

**Approach.** Build a single `:app` module. A Compose `LaunchActivity` owns startup and, in this PR, immediately hands off to a placeholder `MainActivity`. Keeping these activities separate lets P1-2 add sign-in before the handoff and P1-3 replace the placeholder with a Fragment-based Hotwire activity without rewriting startup. Keep the existing Flutter **Android app** check and APK publishing workflow (.github/workflows/release-apk.yml) unchanged through P1-11. The `.debug` suffix allows both apps to be installed at once; the Kotlin **release** identity is the existing Flutter identity and is not for side-by-side installation.

| File under `mobile/android-next/` | Change |
|---|---|
| `settings.gradle.kts`, `build.gradle.kts`, `gradle.properties`, `gradle/libs.versions.toml` | Include only `:app`; declare plugin repositories and Google/Maven Central dependency repositories with `FAIL_ON_PROJECT_REPOS`. Root plugin aliases use `apply false`. Set `android.useAndroidX=true` and `par.compileSdk=37.1`. |
| `gradlew`, `gradlew.bat`, `gradle/wrapper/gradle-wrapper.{jar,properties}` | Generate and commit the Gradle 9.9.3 **bin** wrapper, with executable `gradlew` and a verified `distributionSha256Sum`. |
| `app/build.gradle.kts`, `app/proguard-rules.pro`, `key.properties.example` | Configure variants, versions, signing, lint, and locales as outlined below. Leave shrinking off. Match the four fields and `app/`-relative path convention in the Flutter signing example (mobile/android/key.properties.example), **not** its debug-signing fallback. |
| `.gitignore`, `README.md` | Ignore `/local.properties`, `/key.properties`, `/.gradle/`, `/.kotlin/`, `/captures/`, `/app/release/`, `*.jks`, and `*.keystore`; do not ignore the wrapper. Document setup, CI, signing, the Flutter coexistence window, and the trust policy. The root `.gitignore` already catches `build/` and ignores names like `lib/`, `env/`, and `dist/` at any depth; don't use them for packages. |
| `app/src/main/AndroidManifest.xml`, `app/src/main/res/xml/network_security_config.xml` | `INTERNET`, `supportsRtl`, launcher icon/name, exported `LaunchActivity`, non-exported `MainActivity`, and explicit NSC reference. No `par://auth/callback` registration until P1-2; the Flutter manifest still owns that filter. |
| `app/src/main/res/values/{strings,colors,themes}.xml`, `app/src/main/res/values-iw/strings.xml`, `app/src/main/res/resources.properties`, `app/src/main/res/mipmap-{mdpi,hdpi,xhdpi,xxhdpi,xxxhdpi}/ic_launcher.png` | Base copy below, `unqualifiedResLocale=en`, MDC `Theme.Material3.DayNight.NoActionBar`, and `Theme.PickARecipe.Starting` with a post-splash app theme. Reuse the Flutter launcher assets (mobile/android/app/src/main/res). |
| `app/src/main/kotlin/com/pickel/pickarecipe/{launch/LaunchActivity.kt,main/MainActivity.kt,ui/theme/Theme.kt}` | Call `installSplashScreen()` before `super.onCreate()`. Hand off once and finish. Main renders the localized placeholder, with shared light/dark theme tokens and edge-to-edge insets. No WebView or custom `Application` needed. |

**Gradle outline.** Use AGP 9 built-in Kotlin, with neither `org.jetbrains.kotlin.android` nor `kapt` and neither legacy opt-out flag. Apply the Compose compiler plugin from the root alias so KGP resolves to the same `2.4.21` pin; confirm with `buildEnvironment` because bare AGP 9.5 brings KGP `2.2.10`. Set Java and Kotlin JVM target 17, namespace and release application ID `com.pickel.pickarecipe`, debug `applicationIdSuffix = ".debug"`, `minSdk = 29`, `targetSdk = 36`, and build-tools `37.0.0`. Parse the one `par.compileSdk` property for `compileSdk { version = release(api) { if (minor != null) minorApiLevel = minor } }`; its initial effective value is `release(37) { minorApiLevel = 1 }`.

Use `providers.gradleProperty` for `versionCode` and `versionName`. Require either both or neither; reject a supplied code outside `1..2100000000` and a blank name. Debug without overrides uses code `1` and name `0.0.0-dev`. Require **explicit** version props for release and take their values from P0-7's script (scripts/version_code.py) and the tag, never from a second formula. Load the root `key.properties` with `use`, resolve `storeFile` against `app/`, and require all four fields and an existing keystore. Attach `verifyReleaseInputs` to the release variant via `variant.lifecycleTasks.registerPreBuild(...)`; it reports missing input names, never values. Debug and standalone `lint` must work with neither release props nor a keystore. No unsigned or debug-signed Kotlin release fallback.

Enable `buildFeatures { compose = true; buildConfig = true }`, `androidResources { generateLocaleConfig = true; localeFilters += listOf("en", "iw") }`, and `lint { abortOnError = true; warningsAsErrors = true; checkReleaseBuilds = false }`. Check the packaged locale config resolves to English and Hebrew, not locales inherited from dependencies. Keep `values-iw` only. If lint flags the intentionally pinned target SDK, scope any suppression to that finding; don't relax lint globally.

**Network policy.** Unlike the Flutter NSC, the Kotlin `base-config` permits cleartext **and** declares `system` and `user` trust anchors. Document why the runtime-selected homelab host needs both, and that a device/MDM-installed CA can intercept HTTPS traffic. Use only narrowly scoped `InsecureBaseConfiguration` / `AcceptsUserCertificates` lint suppressions with rationale. No custom trust manager, bypass, or TOFU.

#### Version catalog

Add the entries from `lifecycle` onward and the serialization plugin in 1b, when first used.

```toml
[versions]
agp = "9.5.3"
kotlin = "2.4.21"
compose-bom = "2026.11.01"
core = "1.19.1"
activity = "1.13.0"
splash = "1.2.0"
material = "1.14.0"
lifecycle = "2.11.1"
datastore = "1.3.0"
webkit = "1.18.0"
coroutines = "1.11.0"
serialization = "1.13.0"
okhttp = "5.5.1"
junit = "4.13.2"

[plugins]
android-application = { id = "com.android.application", version.ref = "agp" }
kotlin-compose = { id = "org.jetbrains.kotlin.plugin.compose", version.ref = "kotlin" }
kotlin-serialization = { id = "org.jetbrains.kotlin.plugin.serialization", version.ref = "kotlin" }

[libraries]
androidx-core-ktx = { module = "androidx.core:core-ktx", version.ref = "core" }
androidx-activity-compose = { module = "androidx.activity:activity-compose", version.ref = "activity" }
androidx-splashscreen = { module = "androidx.core:core-splashscreen", version.ref = "splash" }
androidx-compose-bom = { module = "androidx.compose:compose-bom", version.ref = "compose-bom" }
androidx-compose-ui = { module = "androidx.compose.ui:ui" }
androidx-compose-material3 = { module = "androidx.compose.material3:material3" }
material = { module = "com.google.android.material:material", version.ref = "material" }
androidx-lifecycle-runtime-compose = { module = "androidx.lifecycle:lifecycle-runtime-compose", version.ref = "lifecycle" }
androidx-lifecycle-viewmodel = { module = "androidx.lifecycle:lifecycle-viewmodel", version.ref = "lifecycle" }
androidx-datastore-preferences = { module = "androidx.datastore:datastore-preferences", version.ref = "datastore" }
androidx-webkit = { module = "androidx.webkit:webkit", version.ref = "webkit" }
kotlinx-coroutines-android = { module = "org.jetbrains.kotlinx:kotlinx-coroutines-android", version.ref = "coroutines" }
kotlinx-serialization-json = { module = "org.jetbrains.kotlinx:kotlinx-serialization-json", version.ref = "serialization" }
okhttp = { module = "com.squareup.okhttp3:okhttp", version.ref = "okhttp" }
mockwebserver = { module = "com.squareup.okhttp3:mockwebserver3", version.ref = "okhttp" }
junit = { module = "junit:junit", version.ref = "junit" }
```

Import the BOM with `platform(...)`; it selects Compose UI `1.13.0` and Material3 `1.5.0`. If the owner chooses **compileSdk 36**, change only `par.compileSdk=36` for SDK selection in Gradle and CI, and use BOM `2026.06.01` (UI `1.11.4`, Material3 `1.4.0`), core `1.18.0`, and lifecycle `2.10.0`. Leave target/min unchanged and rerun AAR metadata checks on the resolved graph. Verify serialization `1.13.0` with the selected compiler; use `1.12.0` only if there is a demonstrated incompatibility. Don't add Fragment, AppCompat, Hotwire, or auth dependencies until a card uses them directly.

#### Exact CI job

Add under `jobs:` in .github/workflows/ci.yml. Keep the existing workflow triggers and Flutter job. Use the PR SHAs for the path decision and build the checked-out merge result. An irrelevant PR produces a successful job; a broken diff fails rather than silently skipping. Push and dispatch run all steps, preserving the success gate in release.yml:81.

```yaml
  mobile-android:
    name: Android app (Kotlin)
    runs-on: ubuntu-latest
    timeout-minutes: 25
    defaults:
      run:
        shell: bash
        working-directory: mobile/android-next
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
          persist-credentials: false

      - name: Changed paths
        id: changes
        working-directory: .
        env:
          EVENT: ${{ github.event_name }}
          BASE_SHA: ${{ github.event.pull_request.base.sha }}
          HEAD_SHA: ${{ github.event.pull_request.head.sha }}
        run: |
          required=true
          if [[ "$EVENT" == pull_request ]]; then
            if git diff --quiet --no-renames "$BASE_SHA...$HEAD_SHA" -- \
              mobile/ contracts/ ui/frontend/src/lib/native/ .github/workflows/ci.yml; then
              required=false
            else
              status=$?
              if [[ "$status" != 1 ]]; then
                echo "::error::Could not determine Android job inputs (git diff: $status)"
                exit "$status"
              fi
            fi
          fi
          echo "required=$required" >> "$GITHUB_OUTPUT"

      - name: Set up Java
        if: steps.changes.outputs.required == 'true'
        uses: actions/setup-java@v4
        with:
          distribution: temurin
          java-version: '17'

      - name: Set up Gradle
        if: steps.changes.outputs.required == 'true'
        uses: gradle/actions/setup-gradle@<VERIFIED-SHA> # <tag>
        with:
          cache-read-only: ${{ github.event_name == 'pull_request' }}
          validate-wrappers: true

      - name: Ensure Android SDK packages
        if: steps.changes.outputs.required == 'true'
        run: |
          sdk="${ANDROID_HOME:?Hosted runner did not set ANDROID_HOME}"
          api="$(sed -n 's/^par\.compileSdk=//p' gradle.properties)"
          if [[ ! "$api" =~ ^[0-9]+(\.[0-9]+)?$ ]]; then
            echo "::error::Invalid par.compileSdk in gradle.properties"
            exit 1
          fi
          if [[ ! -r "$sdk/platforms/android-$api/android.jar" ||
                ! -x "$sdk/build-tools/37.0.0/aapt2" ]]; then
            sdkmanager --sdk_root="$sdk" --install \
              "platforms;android-$api" "build-tools;37.0.0"
          fi
          test -r "$sdk/platforms/android-$api/android.jar"
          test -x "$sdk/build-tools/37.0.0/aapt2"

      - name: Assemble, test, and lint
        if: steps.changes.outputs.required == 'true'
        run: ./gradlew --no-daemon assembleDebug testDebugUnitTest lint
```

**1a acceptance and size.** Approximately **330–440 hand-written changed lines**, plus generated wrapper and copied binary assets. `testDebugUnitTest` may be `NO-SOURCE` in 1a; don't add a placeholder test. Check debug package coexistence, startup/back behavior, locale packaging, strict release-input failures, and the hosted runner's ability to install the stable `platforms;android-37.1` package. If its SDK manager is too old to see that package, pin the newer command-line tools in the runner setup before merging.

### P1-1b — Server picker + handshake + gates

**Approach.** `LaunchActivity` renders a lifecycle-aware state flow; a `LaunchViewModel` owns the current attempt, storage, and handoff. The compatibility decision is a pure Kotlin function, independent of Android and OkHttp. Keep one picker and one parametrized blocking screen. No auth, bridge transport, or WebView instance is created in this PR.

| File under `mobile/android-next/` | Change |
|---|---|
| `app/src/main/kotlin/com/pickel/pickarecipe/launch/{LaunchActivity,LaunchViewModel,StartupGate}.kt` | Render startup state, cancel a superseded request, ignore stale completions, and hand off once with the canonical server URL. `StartupGate.evaluate(...)` decides protocol compatibility; the coordinator applies storage and WebView checks afterward. |
| `app/src/main/kotlin/com/pickel/pickarecipe/server/{ServerUrl,ServerStore,Handshake,HandshakeClient}.kt` | `normaliseServerUrl`, `isInsecureServerUrl`; Preferences DataStore `read/save/clear` under `server.base_url`; typed schema/parse result; cancellable OkHttp handshake. Inject the DataStore and client inputs for JVM tests; don't store credentials here. |
| `app/src/main/kotlin/com/pickel/pickarecipe/webview/WebViewVersion.kt` | `parseMajor`, `current(context)` via `WebViewCompat.getCurrentWebViewPackage`, and provider-specific Play launch with HTTPS fallback. |
| `app/src/main/kotlin/com/pickel/pickarecipe/ui/{ServerPickerScreen,BlockingScreen}.kt`, `app/src/main/res/drawable/ic_lock_open.xml` | URL field with LTR text inside the RTL-capable layout, inline validation, and an open padlock plus textual HTTP warning. Use Material3 and safe drawing/IME insets. The icon is decorative; the text conveys the warning. |
| `app/src/main/kotlin/com/pickel/pickarecipe/main/MainActivity.kt`, both `strings.xml`, `app/build.gradle.kts`, root `build.gradle.kts`, `gradle/libs.versions.toml`, `README.md` | Wire the canonical URL handoff, add 1b dependencies and strings, and document gate order, HTTP/CA behavior, and the fixture transition. Don't expose the URL in the placeholder or logs. |
| `app/src/test/kotlin/com/pickel/pickarecipe/{server/ServerUrlTest,server/ServerStoreTest,server/HandshakeTest,server/HandshakeClientTest,launch/StartupGateTest,webview/WebViewVersionTest}.kt`, `app/src/test/resources/handshake.v1.json` | Focused JVM tests and a temporary copy of the proposed P0-6 fixture. When `contracts/fixtures/handshake.v1.json` lands, consume it directly as a test resource and delete the copy. |

**URL parity.** Start from the Dart implementation (mobile/lib/src/core/server_store.dart:37) and tests (mobile/test/server_store_test.dart). Trim surrounding Unicode whitespace, reject remaining whitespace with `(?U)\s`, prepend `https://` if no `://`, then parse with `java.net.URI`. Allow only HTTP(S). Lowercase scheme and host with `Locale.ROOT`; require the legacy ASCII hostname pattern or a parsed IPv6 literal matching `[0-9A-Fa-f:.]+` after stripping brackets. Re-add IPv6 brackets once. Drop explicit default ports and reject malformed, empty, zero, overflowing, or `>65535` ports. Strip trailing literal slashes from the **raw** path so `%2F` is not decoded or double-encoded; discard query, fragment, and userinfo. Freeze the shared vectors with iOS, including empty/zero ports and escaped paths, before merging either port.

**Handshake.** GET `<canonical-base>/api/app/handshake`; append to the base path rather than resolving a root-relative path that discards `/recipes`. Send no cookies or auth. Use bounded connect and overall timeouts (e.g. 5 s and 10 s), no cache, and no redirects: a redirect is a connection-check error, not permission to change the selected origin or downgrade HTTPS. For this API-only client set UA to the explicit product token `PickARecipeApp/<BuildConfig.VERSION_CODE> (android; bridge 1)`; don't instantiate a WebView to obtain a browser UA. In P1-3, append that token to the stock **WebView** UA before the first load, as required by AGENTS.md and recognized by web app-mode detection (ui/frontend/src/lib/native/app-mode.ts). UA is not authentication.

Decode schema `1` into a typed model (`web_build`, `bridge_api`, `min_app_build`, `path_config_version`, `features`); tolerate additive keys, check required fields and valid ranges, and bound the response before decoding. There is **no** `server_version`. Don't probe `/api/auth/status` on 404. Debug skips **only** the Android minimum-build comparison when it would block; log that decision without the server address. Schema and bridge checks are identical in both variants.

#### Startup state table

Apply handshake rows in order. **Retry** repeats the failed operation; **Change server** returns to the picker with the last canonical candidate, without overwriting the last accepted address. Only a compatible handshake commits a new address, even if the device then needs a WebView update. Fresh launches recheck the saved server. Rotate without repeating the request; do not hold the platform splash open during network work.

| Input or result | State / screen | Buttons and actions |
|---|---|---|
| Opening; no address or empty address | `Reading` → `Picker` | Progress while reading; **Connect** submits the picker. |
| Nonempty saved address; or valid picker submission | `Checking` | Check the canonical URL. **Change server** cancels the request and opens the picker. Disable duplicate submissions. |
| Invalid picker input or invalid stored address | `Picker` with inline address error | Edit and **Connect**; no request. Don't show or log raw stored credentials if an invalid value is encountered. |
| HTTP candidate | `Picker` with open-padlock warning | **Connect** still allowed. HTTPS is the default; never retry a failed HTTPS request over HTTP. |
| Storage read or write fails | `StorageError` | **Try again** repeats read or write. On a write error, also offer **Change server**. Don't hand off on a failed write. |
| DNS/timeout/I/O, redirect, or non-2xx other than 404 | `Unreachable` | **Try again** / **Change server**. TLS failures use the certificate-specific body, not a bypass button. |
| HTTP 404, regardless of body | `ServerTooOld` | Explain old server **or** wrong instance/address. **Try again** / **Change server**. |
| 2xx with unsupported schema, malformed/oversize payload, missing required data, or inverted bridge range | `UpdateApp` (SEE COORDINATOR NOTE 2: schema>1 → UpdateApp; the rest → NotRecognized) | **Try again** / **Change server**. |
| Valid schema; `min_app_build.android > VERSION_CODE` in release | `UpdateApp` | **Try again** / **Change server**. Equal versions pass. Debug logs and proceeds to bridge checks. |
| Valid schema; `bridge_api.max < 1` | `UpdateServer` | **Try again** / **Change server**. |
| Valid schema; `bridge_api.min > 1` | `UpdateApp` | **Try again** / **Change server**. No app download link until there is a canonical Kotlin distribution channel. |
| Bridge range includes `1` | `Saving` if new, then check WebView | No buttons during the local commit; skip the write if the canonical address is unchanged. |
| Provider absent, version unparseable, or major `<111` | `UpdateWebView` | **Open Google Play** opens `market://details?id=<provider>` via Play Store, then `https://play.google.com/store/apps/details?id=<provider>` if unavailable. Use `com.google.android.webview` if the provider is unknown. **Try again** rechecks the provider only. Show a localized error if neither URI can open. |
| Provider major `>=111` | `Ready` → `MainActivity` | Hand off once and finish `LaunchActivity`. System Back does not return to a stale gate. |

Set `MIN_WEBVIEW_MAJOR = 111` with a comment tying it to Vite 8's Chrome baseline and Tailwind 4. Parse the decimal major segment of `versionName`; don't compare strings or use the OS/API level as a proxy.

#### Complete native strings

Keys in `values/strings.xml` and `values-iw/strings.xml`. The first two ship in 1a; the rest in 1b. (Add `startup_not_recognized_title`/`_body` per coordinator note 2: "Server not recognized" / "The address didn't return a compatible Pick-a-Recipe response. Check the address and try again." — Hebrew "השרת לא זוהה" / "לא התקבלה מהכתובת תשובה תואמת של Pick-a-Recipe. כדאי לבדוק את הכתובת ולנסות שוב." — and retitle the 404 screen `startup_old_server_title` to "Server update needed or wrong address" / "נדרש עדכון לשרת או שהכתובת שגויה".)

| Key | English | Hebrew (`iw`) |
|---|---|---|
| `app_name` | Pick-a-Recipe | Pick-a-Recipe |
| `main_placeholder` | The Android app is still in development. | האפליקציה ל־Android עדיין בפיתוח. |
| `server_picker_title` | Connect to your server | חיבור לשרת שלך |
| `server_address_label` | Server address | כתובת השרת |
| `server_address_example` | recipes.example.com | recipes.example.com |
| `server_address_invalid` | Enter a valid HTTP or HTTPS server address. | יש להזין כתובת שרת תקינה ב־HTTP או ב־HTTPS. |
| `server_http_warning` | This server uses HTTP. Traffic, including passwords, is not encrypted. | השרת משתמש ב־HTTP. התעבורה, כולל סיסמאות, אינה מוצפנת. |
| `server_connect` | Connect | התחברות |
| `startup_reading` | Loading the saved server address… | כתובת השרת השמורה נטענת… |
| `startup_checking` | Checking server compatibility… | תאימות השרת נבדקת… |
| `startup_saving` | Saving the server address… | כתובת השרת נשמרת… |
| `startup_retry` | Try again | ניסיון חוזר |
| `startup_change_server` | Change server | שינוי שרת |
| `startup_old_server_title` | (see note above) | (see note above) |
| `startup_old_server_body` | This server is too old or is not a Pick-a-Recipe server. Check the address, including any path. | השרת ישן מדי או שאינו שרת של Pick-a-Recipe. יש לבדוק את הכתובת, כולל הנתיב אם יש כזה. |
| `startup_update_app_title` | Update the app | עדכון האפליקציה |
| `startup_update_app_body` | This server requires a newer app or sent a response this version cannot read. Install the latest app, then try again. | השרת דורש גרסה חדשה יותר של האפליקציה או החזיר תשובה שהגרסה הזו אינה יכולה לקרוא. יש להתקין את הגרסה העדכנית ולנסות שוב. |
| `startup_update_server_title` | Update the server | עדכון השרת |
| `startup_update_server_body` | This server version is incompatible with the app. Update the server or contact its administrator. | גרסת השרת אינה תואמת לאפליקציה. יש לעדכן את השרת או לפנות למי שמנהל אותו. |
| `startup_unreachable_title` | Could not check the server | לא ניתן לבדוק את השרת |
| `startup_unreachable_body` | Check the address and network connection, then try again. If the server redirects to HTTPS, enter its HTTPS address. | יש לבדוק את הכתובת ואת החיבור לרשת ולנסות שוב. אם השרת מפנה ל־HTTPS, יש להזין את כתובת ה־HTTPS שלו. |
| `startup_tls_body` | Could not establish a trusted HTTPS connection. Ask your server administrator to check its certificate. If the server uses HTTP, enter an address starting with http:// | לא ניתן ליצור חיבור HTTPS מהימן. יש לפנות למי שמנהל את השרת כדי לבדוק את התעודה שלו. אם השרת משתמש ב־HTTP, יש להזין כתובת שמתחילה ב־http:// (`http://` wrapped in U+2066/U+2069 so it stays left to right) |
| `startup_storage_title` | Could not access the saved address | לא ניתן לגשת לכתובת השמורה |
| `startup_storage_body` | The app could not read or save the server address. Try again. | האפליקציה לא הצליחה לקרוא או לשמור את כתובת השרת. אפשר לנסות שוב. |
| `startup_webview_title` | Update Android System WebView | עדכון Android System WebView |
| `startup_webview_body` | This app needs a newer WebView. Update it, return here, and try again. | האפליקציה דורשת גרסה חדשה יותר של WebView. לאחר העדכון יש לחזור לכאן ולנסות שוב. |
| `startup_open_play` | Open Google Play | פתיחת Google Play |
| `startup_open_play_failed` | Could not open Google Play. Check for a WebView update on your device. | לא ניתן לפתוח את Google Play. יש לבדוק אם קיים עדכון ל־WebView במכשיר. |

**1b tests and size.** Target **530–600 changed lines**. Keep the state renderer and tests table-driven. URL vectors cover the full Flutter suite plus mixed case, both default ports, `65535`/`65536`, zero/empty/overflowing ports, Unicode surrounding vs. embedded whitespace, IPv6 brackets, and escaped/subpath preservation. Check DataStore round-trip, clear, empty, and write failure using a temporary store. With MockWebServer, check the exact subpath, UA, unauthenticated GET, 404, no redirect, and failure mapping. Test malformed and additive payloads, conflicting gates and precedence, debug's minimum-build exception, range endpoints, and WebView `110`/`111`/`112`, null, malformed and overflowing versions. **No parallel implementation across 1a and 1b.**

### Local commands for the implementer

Run in your worktree. Linux x64, user-local tool paths, no sudo; ~3 GB. Reuse existing JDK/SDK installs.
- Install Temurin JDK 17 into `$HOME/.local/jdk-17` (checksum-verified), Android cmdline-tools into `$HOME/android-sdk/cmdline-tools/latest` (checksum-verified), `sdkmanager --licenses`, `sdkmanager --install "platforms;android-$api" 'build-tools;37.0.0' 'platform-tools'`, `local.properties` with `sdk.dir`.
- 1a: generate the wrapper with a checksum-verified Gradle 9.9.3 distribution: `gradle wrapper --gradle-version 9.9.3 --distribution-type bin --gradle-distribution-sha256-sum <verified>`. Then:
```bash
./gradlew --no-daemon buildEnvironment :app:buildEnvironment
./gradlew --no-daemon assembleDebug testDebugUnitTest lint
git check-ignore local.properties key.properties app/upload.jks
git ls-files --error-unmatch gradlew gradle/wrapper/gradle-wrapper.jar
# These must fail with the respective validation error.
./gradlew --no-daemon :app:assembleRelease
./gradlew --no-daemon :app:assembleDebug -PversionCode=0 -PversionName=invalid
./gradlew --no-daemon :app:assembleDebug -PversionCode=2100000001 -PversionName=invalid
# Positive release smoke with a disposable test key in an ignored key.properties:
tag=v26.12.0; code="$(python3 ../../scripts/version_code.py -- "$tag")"
./gradlew --no-daemon :app:assembleRelease -PversionCode="$code" -PversionName="${tag#v}"
"$ANDROID_HOME/build-tools/37.0.0/aapt2" dump badging app/build/outputs/apk/release/app-release.apk
"$ANDROID_HOME/build-tools/37.0.0/apksigner" verify --print-certs app/build/outputs/apk/release/app-release.apk
```
(delete the disposable key/key.properties afterwards; never commit them)
- 1b: rerun `./gradlew --no-daemon assembleDebug testDebugUnitTest lint`. No emulator here (no KVM): device smoke tests are deferred; say so.

**Owner decisions and risks.** Confirm compileSdk **37.1** or the 36 fallback before 1a merges. Record explicit acceptance of release trust in user-installed CAs and cleartext to user-selected hosts. Confirm the parity vectors and P0-6 fixture before 1b merges. Neither PR changes web routes, bridge capability, server behavior, or the iOS app; P1-3 must verify that the actual WebView honors the NSC and appends the stock UA suffix correctly.

## Changes from the plan

Parity: iOS: deferred by owner decision 2026-12-02. Android goes first; the
shared URL vectors below are for cross-checking iOS when it resumes.

### P1-1a

- **Base.** 1a is based on `origin/main` e18198d, not 785a6ae. Releases now use
  daily tags (#92), so the release smoke uses `v26.12.03-2` (code `26120302`,
  name `26.12.03-2`) instead of `v26.12.0`. Gradle still takes only
  `-PversionCode` / `-PversionName`.
- **setup-gradle.** Pinned to v6.4.1, the latest stable tag, at commit
  `8da46b539cd8fe6ab27ca75128919a18d757604c` (the tag ref is an annotated tag
  object `7296c772…`; the pin is the commit it points to). v6 defaults to the
  commercial "enhanced" cache, so the job sets `cache-provider: basic`.
- **Debug APK artifact.** The job uploads `app/build/outputs/apk/debug/*.apk`
  as `android-debug-apk` (14 days, `if-no-files-found: error`) whenever the
  build ran, so the owner can pull the latest debug build onto an emulator.
- **Runner.** `ubuntu-latest` now resolves to ubuntu-26.04 (CI run
  46930399824). It also ships `platforms;android-37.1` and build-tools 37.0.0:
  the install branch did not run there.
- **sdkmanager.** The fallback install calls
  `$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager` by path. The hosted
  ubuntu-24.04 image already ships `platforms;android-37.1` and build-tools
  37.0.0 (runner-images Ubuntu2404-Readme), with cmdline-tools 12.0, so the
  install branch normally does not run and no newer cmdline-tools pin is needed.
- **Lint.** Three scoped suppressions: `//noinspection OldTargetApi` on
  `targetSdk = 36`, `@SuppressLint("CustomSplashScreen")` on `LaunchActivity`
  (it installs the system splash and draws none), and the planned
  `InsecureBaseConfiguration` / `AcceptsUserCertificates` in the NSC. One
  departure from "don't relax lint globally": `NewerVersionAvailable`,
  `GradleDependency` and `AndroidGradlePluginVersion` are `informational`,
  because they compare pins with what upstream published today. Kotlin 2.5.0
  shipped after the plan, and `NewerVersionAvailable` failed an unchanged build
  on it. They still show in the lint report, as hints. The 2.4.21 pin is kept.
- **Backup rules.** `data_extraction_rules.xml` (API 31+) and
  `full_backup_content.xml` (API 29-30) include only
  `files/datastore/server.preferences_pb`, so cloud backup and device transfer
  carry the server address and nothing else; P1-2's tokens are never backed up.
- **CI scope.** The changed-paths step now also skips the build on push
  (`github.event.before...github.sha`) and dispatch (merge base with
  `origin/main`), so an Android download flake can't hold up a server release
  or a yt-dlp bump. Every SHA is checked against `^[0-9a-f]{40}$` first; a
  missing, all-zero, unknown or equal base builds. Simulated locally for push
  (Android, server-only, zeros, short, injected, unknown), pull request
  (server-only, Android, missing) and dispatch (branch, main, server-only
  branch). The Gradle wrapper retries downloads 3 times, the setup-gradle
  cache is written only on the default branch (its default), and a step
  checks that `assembleRelease` without inputs fails with "Release build is
  missing: versionCode, versionName, key.properties".
- **Debug signing.** `app/debug.keystore` (alias `androiddebugkey`, passwords
  `android`) is committed so every CI debug APK updates the previous one; each
  CI build had been signed with a fresh key, and the Mac's auto-install failed
  with `INSTALL_FAILED_UPDATE_INCOMPATIBLE` from 18:33 on 2026-12-02. The key is
  public; `verifyReleaseInputs` refuses it as a release keystore. The first
  stable-key APK still differs from the installed one, so the emulator needs
  one uninstall.
- **Debug name.** `src/debug/res/values/strings.xml` names the debug app
  "Pick-a-Recipe (dev)".
- **Build tools.** `par.buildTools=37.0.0` in `gradle.properties` is the one
  switch for Gradle's `buildToolsVersion` and CI's SDK install.
- **Device checks.** Not done in the QA thread: it has no device access (the
  Mac's emulator is not a T3 device host there). The instrumented tests from 1b
  passed on the Mac emulator (`par-pixel-36`, Android 16, WebView 133) through a
  Mac delegate. Coexistence, startup/Back and the splash still need a check on
  the device. The launcher and splash icon is the Flutter template's default
  logo, copied from `mobile/android`, not a Pick-a-Recipe icon; a real adaptive
  icon is a follow-up.
- **Owner sign-off 2026-12-02:** compileSdk 37.1; release builds trust
  user-installed CAs; release builds allow cleartext, with the picker's HTTP
  warning.
- **`values-night/colors.xml`.** Added so the splash and window background
  follow dark mode. Colours are the web app's `theme_color` `#6366F1` and
  `background_color` `#0F172A`, with `#F8FAFC` for light.
- **`gradle.properties`.** Also enables the build cache and configuration
  cache; all local runs below used the configuration cache.
- **compileSdk 36 fallback.** Checked in a scratch copy: `par.compileSdk=36`
  with BOM 2026.06.01 and core 1.18.0 compiles and packages with
  `compileSdkVersion='36'`, and the unmodified catalog with 36 is refused by the
  AAR metadata check. Lint then fails on lifecycle 2.9.4 (pulled in
  transitively), whose lint checks are too old for AGP 9.5
  (`ObsoleteLintCustomCheck`). Pinning lifecycle 2.10.0, as the plan's fallback
  says, clears it; until 1b adds lifecycle to the catalog, a 1a-only fallback
  must add that pin.
- **Size.** 1a is above the 330–440 estimate: about 1,020 changed lines with
  this plan (about 360 of them), about 660 without, both excluding the
  generated wrapper, the PNGs and the keystore. The CI job alone is about 130
  lines.

### Verified toolchain values

| Value | Source | Result |
|---|---|---|
| Gradle 9.9.3 bin `distributionSha256Sum` | `services.gradle.org/distributions/gradle-9.9.3-bin.zip.sha256` | `4f2135b741f272acc88c168a52202a0a63fceee0cd61ee753da79694cd2b1e4b`; download checked with `sha256sum -c` |
| Gradle 9.9.3 wrapper jar | `…/gradle-9.9.3-wrapper.jar.sha256` | committed jar matches |
| Temurin JDK 17 | Adoptium API `v3/assets/latest/17/hotspot` | `jdk-17.0.21.1+2`, `OpenJDK17U-jdk_x64_linux_hotspot_17.0.21.1_2.tar.gz`, sha256 `0b0ac5eab6db6abaec68c9913bcddb31321e5da411c45073d520d9c125e6f7b4` |
| cmdline-tools | `dl.google.com/android/repository/repository2-3.xml`, `cmdline-tools;latest` (23.0) | `commandlinetools-linux-16111833_latest.zip`, sha1 `e025545c62a8e64c7559119566a569fb1dec5f60` |
| setup-gradle | `gh api repos/gradle/actions/git/ref/tags/v6.4.1`, `…/commits/v6.4.1` | commit `8da46b539cd8fe6ab27ca75128919a18d757604c` |

### Re-review of the review fixes (Copilot gpt-6.2-sol, 2026-12-02)
- **Blocker fixed:** the release guard compared the keystore's path, so a renamed copy of the public debug keystore could sign a release. `verifyReleaseInputs` now opens the release keystore and refuses it when its signer's public key equals the debug key's, or when it can't be opened or the alias is missing. Checked by hand: a renamed copy and a wrong password both fail with the message; a fresh keytool key builds and `apksigner` shows its own signer.
- **Changed-paths step:** a push now compares the old and new tip trees (two-dot), so a force-push that removed an Android file builds. A pull request and a dispatch compare against an explicit merge base and build when there is none. Simulated: 11 cases (unrelated/Android pushes, force-push removal, all-zero and unknown `before`, PRs with and without a merge base, dispatches on a branch and on main).
- **Debug label:** the Hebrew launcher reads "Pick-a-Recipe (פיתוח)". `app_name` is no longer `translatable="false"`; the brand stays the same in both languages.

### P1-1b

- **Verdicts (coordinator note 2).** A 2xx reply whose `schema` is an integer
  above 1 means "update the app". Any other unreadable 2xx reply means "server
  not recognized" (`startup_not_recognized_title`/`_body`, English and Hebrew):
  malformed, over 64 KiB, missing fields, `schema` below 1 or not an integer,
  or an inverted bridge range. A 404 keeps the old-server body under the new
  title "Server update needed or wrong address".
- **Fixture.** `app/src/sharedTest/resources/handshake.v1.json` (moved from
  `app/src/test/resources` for the device tests) is a byte-for-byte
  copy of `contracts/fixtures/handshake.v1.json` from the P0-6 branch (commit
  26a4e4f). Field names and types follow `api_app_handshake` in that branch's
  `ui/app.py`: `schema` int, `web_build` string, `bridge_api.{min,max}` int,
  `min_app_build.{ios,android}` int, `path_config_version` string, `features`
  object.
- **Strict integers.** kotlinx.serialization accepts `"1"` for an `Int`, so the
  parser rejects quoted numbers in `bridge_api` and `min_app_build` explicitly,
  as Swift's `JSONDecoder` would. kotlinx's `parseToJsonElement` also takes unquoted words
  such as `<html>` or `yes` as primitives, so the parsed tree is walked and
  any unquoted primitive other than `true`, `false`, `null` or a JSON number
  makes the reply "not recognized".
- **Valid ranges.** A bridge range is valid when `0 <= min <= max`, so
  `{0, 0}` reaches "update the server". Negative values or `min > max` mean
  "not recognized". `features` is decoded as a JSON object, so a later
  non-boolean feature does not fail the handshake.
- **URL parsing.** Host and port are parsed by hand rather than with
  `java.net.URI`, which silently falls back to a registry authority on a bad
  port and rejects some characters in userinfo and query that are dropped
  anyway. Query and fragment are cut first. `URI` only checks the path and
  percent-encodes non-ASCII characters in it. Ports with leading zeros count by
  value, so `:0443` is the default port and is dropped. Internationalized host
  names are refused, as in the Dart version. Dot segments (`.`, `..`, and
  their `%2e` forms) are refused rather than resolved, so the address checked
  is the address saved. As a last step the canonical URL must also parse with
  OkHttp's `toHttpUrlOrNull`, which catches empty labels and bad IPv6 groups
  the patterns let through. U+0085 counts as whitespace, as in Dart.
- **Buttons.** The WebView screen offers no "Change server": the failure is
  not about the address. "Try again" there rechecks only the provider. The
  storage-read screen offers "Change server" so a store that keeps failing
  doesn't trap the user; a corrupt store file is replaced with an empty one
  (`ReplaceFileCorruptionHandler`), which opens the picker.
- **WebView version.** For `com.google.android.webview` and
  `com.android.webview` the major comes from `versionName`. Other vendors
  number their own packages, so for them it comes from `Chrome/<major>` in
  `WebSettings.getDefaultUserAgent`; if the user agent has no `Chrome/<major>`,
  the app lets the WebView through rather than block one it can't judge. If
  `getDefaultUserAgent` throws, the provider can't load, so the WebView screen
  blocks and "Try again" rechecks. Patterns use
  `[0-9]`, not `\d`, which matches any Unicode digit on Android.
- **Checking screen.** It shows the canonical address being checked, left to
  right even in Hebrew, so a rewrite such as `https://a@evil.com` →
  `https://evil.com` is visible before anything is saved.
- **Device tests.** `app/src/androidTest/.../DeviceRuntimeTest` runs the
  shared URL vectors, `parseMajor`/`parseChromeMajor` (ASCII digits only) and
  the fixture parse on Android's runtime, plus a read of the device's own
  WebView provider and user agent. The vectors and fixture live in
  `src/sharedTest`, which both test source sets include. Run it with
  `./gradlew connectedDebugAndroidTest` against an emulator; it passed 4/4 on
  `par-pixel-36` (Android 16, WebView 133.0.6943.137). CI compiles it
  (`assembleDebugAndroidTest`) but doesn't run it. Follow-up: a CI emulator job.
- **Known limitations.** "Change server" is practically unreachable once a
  saved server checks fast: the Checking screen is gone before it can be
  tapped, and the next screen is the main one. Process death while the picker
  is open re-checks the old saved server on restart instead of reopening the
  picker. Both are left for P1-2, which adds a settings route back to the
  picker.
- **Keyboard.** `LaunchActivity` hosts the picker, so it, not only
  `MainActivity`, sets `windowSoftInputMode="adjustResize"`.
- **Tests.** `LaunchViewModelTest` runs on the JVM: `kotlinx-coroutines-test`
  sets a single-thread main dispatcher, `unitTests.isReturnDefaultValues`
  turns `Log` into a no-op, and MockWebServer plus a file-backed DataStore
  stand in for the server and disk. It covers a stale success after Change
  server, Change server during a check, a write failure retried without a new
  request, the WebView gate after the save, an invalid stored value, a double
  submit (the second is ignored while the same address is checking), a corrupt
  store and a read error. The device smoke tests (startup, Back, rotation,
  RTL, Play launch) need an emulator.
- **Size and split.** 1b is about 1,250 changed lines, roughly double the
  target. It is three commits, each of which builds, tests and lints on its
  own. They can become three stacked PRs: the server address (URL and store),
  the handshake and gate, and the startup UI.

## Shared URL vectors

`normaliseServerUrl` input and canonical output (`rejected` = null). Escapes
such as `\u00a0` are the Kotlin literals in `sharedTest/.../UrlVectors.kt`;
`ServerUrlTest` (JVM) and `DeviceRuntimeTest` (device) assert every row. iOS: deferred by owner decision 2026-12-02; check these
when the iOS port resumes.

| Input | Output |
|---|---|
| **mobile/test/server_store_test.dart** | |
| `recipes.example.com` | `https://recipes.example.com` |
| `http://192.168.1.10:5006` | `http://192.168.1.10:5006` |
| `  https://recipes.example.com  ` | `https://recipes.example.com` |
| `https://recipes.example.com/` | `https://recipes.example.com` |
| `https://example.com/recipes///` | `https://example.com/recipes` |
| `example.com:8443/recipes` | `https://example.com:8443/recipes` |
| `https://example.com/app?tab=1#top` | `https://example.com/app` |
| `http://[::1]:5006` | `http://[::1]:5006` |
| `https://bob:hunter2@example.com` | `https://example.com` |
| (empty) | rejected |
| `   ` | rejected |
| `ftp://example.com` | rejected |
| `javascript://example.com` | rejected |
| `https://` | rejected |
| `where are my recipes` | rejected |
| **Case and default ports** | |
| `HTTPS://Recipes.Example.COM/Path` | `https://recipes.example.com/Path` |
| `https://example.com:443` | `https://example.com` |
| `http://example.com:80/` | `http://example.com` |
| `https://example.com:80` | `https://example.com:80` |
| `http://example.com:443` | `http://example.com:443` |
| `example.com:0443` | `https://example.com` |
| **Port range and shape** | |
| `example.com:65535` | `https://example.com:65535` |
| `example.com:65536` | rejected |
| `example.com:0` | rejected |
| `example.com:` | rejected |
| `example.com:/recipes` | rejected |
| `example.com:99999999999999999999` | rejected |
| `example.com:-1` | rejected |
| `example.com:80a` | rejected |
| **Whitespace: surrounding is trimmed, embedded is refused** | |
| `\u00a0\u2003recipes.example.com\u3000\n` | `https://recipes.example.com` |
| `recipes.\u00a0example.com` | rejected |
| `recipes.example.com\t/x` | rejected |
| `\uFEFFrecipes.example.com` | `https://recipes.example.com` |
| `recipes.\uFEFFexample.com` | rejected |
| `recipes.example.com\u0085` | `https://recipes.example.com` |
| `recipes.\u0085example.com` | rejected |
| **IPv6** | |
| `[::1]:5006` | `https://[::1]:5006` |
| `http://[FE80::1]` | `http://[fe80::1]` |
| `http://[::1]:443` | `http://[::1]:443` |
| `https://[::1]:443/` | `https://[::1]` |
| `http://[::1` | rejected |
| `http://::1` | rejected |
| `http://[[::1]]` | rejected |
| `http://[127.0.0.1]` | rejected |
| `http://[fe80::1%25en0]` | rejected |
| `http://[:::::]` | rejected |
| `http://[1:2:3:4:5:6:7:8:9]` | rejected |
| `http://[::1.2]` | rejected |
| **Paths: escapes kept, raw trailing slashes stripped** | |
| `https://example.com/a%2Fb/` | `https://example.com/a%2Fb` |
| `https://example.com/a%2F` | `https://example.com/a%2F` |
| `https://example.com/caf%C3%A9` | `https://example.com/caf%C3%A9` |
| `https://example.com/café` | `https://example.com/caf%C3%A9` |
| `https://example.com/%zz` | rejected |
| `https://user@example.com:8443/r/?x=1` | `https://example.com:8443/r` |
| `https://example.com#frag` | `https://example.com` |
| **Dot segments: refused, not resolved** | |
| `https://example.com/recipes/..` | rejected |
| `https://example.com/./recipes` | rejected |
| `https://example.com/%2e%2e/x` | rejected |
| `https://example.com/r/%2E` | rejected |
| `https://example.com/r.d/..x` | `https://example.com/r.d/..x` |
| **Hosts** | |
| `https://exa_mple.com` | rejected |
| `https://-example.com` | rejected |
| `https://rëcipes.com` | rejected |
| `https://:443` | rejected |
| `https://a..b` | rejected |

### Found on a real emulator (2026-12-02)
- The app crashed on launch with `PatternSyntaxException`: Android's ICU regex rejects the `(?U)` flag that desktop Java (and so the JVM unit tests) accepts. `ServerUrl.kt` now tests characters with `Char.isWhitespace()` plus U+FEFF, matching Dart's `\s` and `trim()`. New vectors: U+FEFF leading (trimmed) and embedded (refused). Lesson: avoid regex flags in code that only JVM tests cover; P1-3 should add an instrumented smoke test.
