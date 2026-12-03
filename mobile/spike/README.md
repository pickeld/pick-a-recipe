# P1-0 navigator spike: shared contract (Android)

Throwaway code on `spike/p1-0-navigator`, which never merges. The spike now
picks the **Android** navigator only; iOS is parked, and its measurements are
`deferred-ios` in `shared/scenarios.json`. The plan is
`docs/plans/p1-0-navigator-spike.md`.

Two lanes build on this base, each only in its own directory:

| Lane | Directory | applicationId |
|---|---|---|
| A, Hotwire | `mobile/spike/android-hotwire/` | `com.pickarecipe.spike.hotwire` |
| B, own navigator | `mobile/spike/android-navigator/` | `com.pickarecipe.spike.navigator` |

Lanes never edit anything outside their directory: not `shared/`, `harness/`,
the workflow or the web app. If the contract is wrong, report it instead.

## Toolchain and project shape

Both variants use the toolchain Hotwire Android 1.4.1 builds with, so A and B
are comparable: AGP 8.13.2, Kotlin 2.3.0, Gradle 9.2.0 (commit the wrapper),
JVM 17, `compileSdk` 35 or later, `minSdk` 29. A uses exactly
`dev.hotwire:core:1.4.1` and `dev.hotwire:navigation-fragments:1.4.1`.

Each variant is a standalone Gradle project with `settings.gradle.kts` at its
root and one application module named `app`, so CI finds
`app/build/outputs/apk/debug/*.apk` and `app/build/outputs/apk/androidTest/debug/*.apk`
after `./gradlew assembleDebug assembleDebugAndroidTest`. CI marks a variant
`absent` when its directory has no Gradle project, and `build_failed` when the
build fails; neither ever counts as a pass.

Include the shared driver without copying it, in `app/build.gradle.kts`:

```kotlin
android {
    defaultConfig { testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner" }
    sourceSets["androidTest"].kotlin.srcDir("../../harness/android")
}
dependencies {
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    androidTestImplementation("androidx.test.uiautomator:uiautomator:2.3.0")
}
```

The driver is `harness/android/NavigationInstrumentedTest.kt`, package
`com.pickarecipe.spike.harness`. It is a black box: it taps and swipes with
UiAutomator, reads the app's state from one status view, and posts samples to
`serve.py`. It runs in the app's process, so the app must allow cleartext HTTP
to `10.0.2.2` (spike-only network security config).

## The server

`harness/serve.py` runs the real Flask app (`AUTH_MODE=local`, disposable data,
offline nutrition) and serves a `VITE_PAR_SPIKE=1` build of the SPA:

```bash
pip install -r requirements.txt
(cd ui/frontend && npm ci && npx tsc -b && VITE_PAR_SPIKE=1 npx vite build)
python3 mobile/spike/harness/serve.py --dist ui/frontend/dist --out /tmp/spike-out
```

It seeds the account `spike` (password `spike-password-0001`, the constant
`SPIKE_PASSWORD`; not a secret, never written to artifacts) through
`/api/setup`, and two long recipes. The emulator reaches it at
`http://10.0.2.2:5006`; that exact origin is the only trusted one. The
channel-audit iframe uses a second origin, `http://10.0.2.2:5007`.

Spike endpoints, never routed into the SPA: `/__spike/fixture` (recipe IDs),
`/__spike/faults` (arm a one-shot `status` or `drop` failure for a `document`
or `api` path), `/__spike/samples`, `/__spike/requests`, `/__spike/ua/<nonce>`
(logs the request, redirects to `/`) and `/__spike/probe`.

Sign-in goes through the real P0-9 handoff (`web_session_handoff`), done by
the driver as a native shell would (AGENTS.md "WebView session"):
`POST /api/mobile/auth/login` for a Bearer token, `POST /api/mobile/web-session`
for a one-time code, then a main-frame load of
`/auth/app-session?code=…&next=/`. `serve.py` sets a fresh `JWT_SECRET_KEY`
per run so those endpoints answer. The driver loads that URL twice in a
throwaway WebView of the app's own process, so the session cookie lands in the
store every app WebView uses: first with a plain `loadUrl(url)`, which the
server must refuse (redirect to `/login`) while leaving the code unspent, then
with `loadUrl(url, mapOf("X-PAR-Handoff" to "1"))`, which must sign in with the
same code. Chromium sends no `Sec-Fetch-Site` to `http://10.0.2.2`, so the
header is the server's only check there. Only that one load carries the
header. `serve.py` logs each request's `X-PAR-Handoff`, `Sec-Fetch-Site` and
redirect path, and the samples quote them.

If the app still shows `/login`, the driver falls back to the real form in the
app's own WebView, setting the fields with the native value setter, firing
`input`, and submitting once React has the values. `signin`'s case says which
path worked (`handoff` or `form`), and `run-android.sh` warns on a fallback.
`signin` passes when the extract tab renders and the page's
`fetch('/api/me')` answers 200. Never inject a cookie. The variants never load
`/auth/*` themselves. When sign-in fails, `signin` fails with the server's
last 40 requests, and `run-android.sh` raises a CI error and notes it in the
summary.

## What every app must do

### Launch

The driver starts the launcher activity with `FLAG_ACTIVITY_NEW_TASK` (and
`CLEAR_TASK` unless it is checking a relaunch), with these extras:

| Extra | Values | Meaning |
|---|---|---|
| `par.server` | `http://10.0.2.2:5006` | Origin to load and trust |
| `par.locale` | `en`, `he` | App language and layout direction (Hebrew is RTL). Append `?par_locale=<locale>` to the first URL each WebView loads; the web strips it and keeps the choice. |
| `par.pool` | `off`, `standby`, `n/a` | B: no standby, or exactly one unattached standby WebView preloaded to a neutral same-origin page (`/__spike/fixture` is fine), never the measured recipe. A ignores it. |
| `par.start_path` | e.g. `/__spike/probe` | Load this path in the initial tab instead of `/` (audits only). |
| `par.harness` | `true` | Show the status view and the kill button. |
| `par.fresh` | `true` | Start at the tab roots and forget saved stacks. Set on every launch except the relaunch check (`appRelaunchVerify`), which leaves it off so the app restores the selected tab and its top screen. |

Without `par.start_path`, open the `extract` tab at `/`. The server redirects
a signed-out `/` to `/login`, which is shown in place (`auth_fallback`).

### Navigation

Follow `shared/path-config.json`: four lazily created web tabs (`extract` `/`,
`library` `/library`, `planner` `/planner`, `shopping` `/shopping`), recipe
pushes, cook mode `fullscreen` over the tab bar, `/login` in place. Match the
path without its query; anything not listed is a `push`; another origin opens
the browser; `/api`, `/auth`, `/logout`, `/socket.io` never load in a WebView.

Keep the previous screen alive on back (B: retain its WebView), recover from
renderer death (`onRenderProcessGone`: recreate WebViews and reload each
screen's URL), and persist the selected tab and each tab's stack of URLs so a
relaunch after force-stop shows the same tab and top screen. Show a native
error view on a main-frame HTTP error or connection failure (and in A, on
Hotwire's visit error), with a Retry that reloads the same URL.

### Native IDs

Android resource IDs (`By.res(pkg, id)`):

| ID | What |
|---|---|
| `par_tab_bar` | The tab bar; hidden (not just covered) while cook mode is shown |
| `par_tab_extract`, `par_tab_library`, `par_tab_planner`, `par_tab_shopping` | The tab buttons |
| `par_error` | The native error view, present only while shown |
| `par_error_retry` | Its Retry button |
| `par_harness_status` | A `TextView` whose text is the status JSON below; present whenever `par.harness` is set. A 1 dp, nearly transparent view is fine. |
| `par_harness_kill_renderer` | A button that loads `chrome://crash` in the current WebView |

Web elements are found by accessible name (`content-desc`, else text), set by
the spike build (`ui/frontend/src/lib/native/spike-ui.tsx`):

| Name | What |
|---|---|
| `par.ready.<route>` | Present once the route's real content has rendered; routes `extract`, `library`, `recipe`, `cook`, `planner`, `shopping`, `login` |
| `par.failed.<route>` | Instead of ready when the route's data failed |
| `par.link.recipe` | On tab roots: the first seeded recipe |
| `par.link.recipe2` | On a recipe: the other seeded recipe |
| `par.link.cook` | On a recipe: its cook mode |
| `par.link.missing` | On a recipe: an unknown recipe, so the route fails |
| `par.overlay.open`, `par.overlay`, `par.overlay.close` | The web overlay control, the overlay, its close button |
| `par.login.username`, `par.login.password`, `par.login.submit` | The sign-in form (the driver no longer types into it) |

The driver finds web elements in the visible WebView with `evaluateJavascript`
(`[data-par-id]` for ready markers, else `[aria-label]`), not through the
accessibility tree: UiAutomator skips Chromium nodes that are not visible to
the user, which includes the `sr-only` ready markers. It still taps with
UiAutomator at the element's on-screen centre, so the app sees a real touch,
and only once no shown, clickable native view above the WebView (Hotwire's
progress view or screenshot) covers that point.
The fixture bar is fixed to the bottom of the viewport so its links stay on
screen after a scroll. It reads `par_harness_status` from the view itself
(the driver runs in the app's process) and the scroll from
`window.__parSpike.scroll()` once two reads 150 ms apart agree.

### Status JSON

Update `par_harness_status` whenever any field changes. Missing fields read as
unmeasured, never as passes.

```json
{
  "variant": "android-navigator",
  "selected_tab": "library",
  "url": "http://10.0.2.2:5006/library/abc",
  "depth": 2,
  "tab_bar_visible": true,
  "pool": "off",
  "webviews": 3,
  "error_view": false,
  "renderer_gone": 0,
  "bridge_ready": 4,
  "ua_js": "<navigator.userAgent of the current page>",
  "native_class": true,
  "scroll": { "container": "element", "top": 412, "left": 0 },
  "overlay_open": false,
  "last_sample": { "seq": 7, "path": "/library/abc", "push_to_paint_ms": 182.4, "first_visit": false, "standby_used": true },
  "last_visit": { "...": "the latest visitCompleted entry from window.__parSpike.events" },
  "back": { "started": 3, "progressed": 41, "cancelled": 1, "committed": 2, "back_sent": 1 },
  "wire": { "visitProposed": 2, "visitStarted": 5, "visitRendered": 4, "visitCompleted": 4, "overlayState": 2 },
  "probe": { "main_accepted": 1, "frame_accepted": 0, "refused": 4 }
}
```

- `url`, `depth`, `selected_tab`: the visible screen. `webviews`: live WebView instances, standby included.
- `bridge_ready`: documents whose first `par` message (the web's `visitStarted`) has arrived.
- `ua_js`, `native_class`: read with `evaluateJavascript` (`navigator.userAgent`,
  `document.documentElement.classList.contains('native-app')`).
- `scroll`: `window.__parSpike.scroll()` in the visible WebView, read after each visit and each back.
- `last_sample.push_to_paint_ms`: monotonic (`SystemClock.uptimeNanos`) time
  from the `ACTION_UP` that activated the link (`dispatchTouchEvent`) to the
  later of the native transition ending and receipt of the web's
  `visitRendered` for the target path. `seq` increases by one per sample.
  Never use Hotwire's `visitRendered` for this clock.
- `back`: `OnBackPressedCallback`/`OnBackAnimationCallback` counts. `back_sent`
  counts `app/back` messages sent to the web: only on a committed gesture
  while `overlay_open` is true, never on a cancel and never to pop a screen.
- `wire`: `app` messages received from the visible WebView, by event. The
  counters are cumulative for the process and count a message only if its
  WebView is visible when it arrives, whichever WebView that is.
- `probe`: messages with ids starting `probe-` accepted or refused, on every
  channel the app exposes (`ParBridge`; A also `TurboSessionChannel`).

## Web contract

The spike build runs on main's navigation seam (P0-11a, merged; the contract
is main's `contracts/bridge-contract.json`, unchanged). Main's seam posts
`visitProposed` (AppLink and the click interceptor), runs inbound `navigate`,
`back` and `refresh`, and its overlay stack posts `overlayState`. The spike
posts `visitStarted`, `visitRendered` and `visitCompleted` itself, once the
route's content is ready; in a spike build main's earlier `RenderedMarker` is
muted so there is one of each. Every message is `{id, component: "app", event, data}` with `data.metadata.{url, v}`.

| Direction | Event | data |
|---|---|---|
| web → native | `visitProposed` | `{path, action: "advance"}` when a same-origin SPA link is tapped. B acts on it (push, switch tab, present). Once Hotwire's adapter has registered, A gets the tap through Turbo instead and this is not sent. |
| web → native | `visitStarted` | `{path}` when a visit begins, including the document load, before React renders |
| web → native | `visitRendered`, then `visitCompleted` | `{path}` once the route's content is ready and painted (two frames) |
| web → native | `overlayState` | `{open}` when the web overlay opens or closes |
| web → native | `refreshDone` | `{}` after a `refresh` |
| native → web | `navigate` | `{path, action?: "advance"\|"replace"}` runs in this WebView's router (`window.__par.emit('navigate', …)`) |
| native → web | `back` | `{}` closes the open overlay; does nothing without one |
| native → web | `refresh` | `{}` reloads the page's data |

A failed or cancelled visit sends `visitStarted` and nothing more: P0-11a has
no failure event (see `missing_route`). Visit IDs, outcomes, restoration IDs,
restore reports and timings are in `window.__parSpike.events` only.

Bridge rules (AGENTS.md): append `PickARecipeApp/<build> (android; bridge 1)`
to the stock UA with one space before `(`, on the first request too; listen
with `WebViewCompat.addWebMessageListener` named `ParBridge`, allowed origin
exactly `http://10.0.2.2:5006`, main frame only (check `isMainFrame`); never
`addJavascriptInterface`. Install the listener before the first load, and the
supported-component list too: this spike registers no components, so set
`data-bridge-components=""` with a document-start script. Call
`window.__par.receive`/`emit` only after `onPageFinished` and, from then on,
after the first `visitRendered` of the current document. One reply per
request, within 5 s.

### Variant A only

The spike build defines `window.Turbo` (`ui/frontend/src/lib/native/turbo-shim.ts`),
coded and tested against hotwire-native-android 1.4.1's `turbo.js`. It stays
`undefined` until the first route has rendered, then `turbo:load` fires, so
`pageLoaded` waits for real content whether `turbo.js` arrives before or after.
Restore visits go back or forward in React Router history to the entry with
that restoration ID and restore its scroll; an unknown ID replaces the current
entry and is reported `missing-id`, never pushed. There are no Turbo
snapshots: `hasCachedSnapshot()` is always false. Set Hotwire's origin trust
policy to exactly the server origin, register zero bridge components, and
don't translate between Hotwire and `par` envelopes.

## Scenarios

`harness/run-android.sh` runs one test method per `am instrument`, in this
order, per variant, on one AVD: `signin` (which records `web_session_handoff`
too), `ua_audit`, `channel_audit`,
`push_to_paint` (each block and pool state, English), `tabs_memory` (each pool
state), `back_restore` and `predictive_back` (English and Hebrew),
`cook_presentation`, `renderer_death`, `app_relaunch` (prepare, force-stop,
verify, which also records `cookie_persistence`), `error_http500`,
`error_offline`, `missing_route`. `hidden_api_audit` is each lane's own check
of its APK, recorded by the lane. Parked with iOS, status `deferred-ios`:
`liquid_glass`, `ios_swipe_back`, `ios_memory`, `ios_network_process_cookies`.
`shared/scenarios.json` describes each one
and its metrics; `smoke` runs 3 push samples per block in one block, `full`
15 per block in two blocks with the pool order alternated.

## Artifacts

Samples follow `shared/metrics.schema.json` (`samples.jsonl`, one object per
line; `samples.csv` in `sample_columns` order): run and source, API level,
device, WebView version, variant, scenario, case, metric, value, unit, pool,
locale, cache (`first`, `repeat`), block, attempt, sample index, outcome
(`pass`, `fail`, `error`, `unmeasured`, `deferred-ios`), reason, evidence,
time. Each CI job also writes `manifest.json` (toolchain, device, variant
status). `summarize.py aggregate` reports p50/p90 per condition, coverage of
every expected scenario, and the frozen pool gate from `scenarios.json`.

## CI

`.github/workflows/spike-mobile.yml` runs on every push to
`spike/p1-0-navigator`: `web` (tests and the spike build, uploaded as
`frontend-dist`), `android` on API 35 and 36 (`google_apis`, x86_64, gesture
navigation, animations on), and `summarize`. Commit `full` to
`shared/profile` for the full run. Artifacts upload even when a job fails.
