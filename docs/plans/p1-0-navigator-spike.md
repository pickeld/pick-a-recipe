# P1-0 implementation plan: choose the mobile navigator

**Recommend a paper gate followed by four thin prototypes, not four full navigators.** Option B is the default if Hotwire cannot meet the bridge trust rules or reliably restore React Router history. Still measure Hotwire on both platforms in the isolated spike: its retained WebView and screenshot-backed transitions are useful baselines even if it cannot ship. Decide the warm pool separately for each platform.

**Resolve CI on day 1.** (See coordinator correction 1: push-triggered spike workflow on the spike branch.)

## Scope and parallel work

Branch `spike/p1-0-navigator` from verified `785a6ae`. Freeze fixtures, event semantics, and artifact schemas before handing out the worktrees. Only the web lane touches frontend files; only the harness lane touches workflow or shared fixtures. No spike code merges.

| Lane | Files owned on the spike branch | What it delivers |
|---|---|---|
| Web | `ui/frontend/src/lib/native/{spike-lifecycle.ts,spike-lifecycle.test.ts,turbo-shim.ts,turbo-shim.test.ts}`; guarded integration in `main.tsx`, `App.tsx`, and the fixture route components | One built SPA for all four apps; real route-ready markers, test links, overlay controls, and the A-only Turbo adapter |
| iOS A | `mobile/spike/ios-hotwire/{project.yml,App/HotwireHost.swift,App/ParBridge.swift,Package.resolved}` | Exact Hotwire iOS 1.3.1; four tabs, push/restore, error hook, UA and channel audit |
| iOS B | `mobile/spike/ios-navigator/{project.yml,App/Navigator.swift,App/WebScreen.swift,App/ParBridge.swift}` | UIKit tab/navigation stacks, retained screens, cold versus one standby `WKWebView` |
| Android A | `mobile/spike/android-hotwire/`: standalone Gradle project; `HotwireHost.kt`, `ParBridge.kt`, `OverlayBack.kt` | `dev.hotwire:core` and `navigation-fragments` 1.4.1; UA override, restore, error hook, predictive-back evidence |
| Android B | `mobile/spike/android-navigator/`: standalone Gradle project; `Navigator.kt`, `WebScreen.kt`, `ParBridge.kt`, `OverlayBack.kt` | AndroidX tab/fragment stacks, retained screens, cold versus one standby `WebView` |
| Fixtures, UI drivers, CI | `mobile/spike/shared/{path-config.json,scenarios.json,metrics.schema.json}`; `mobile/spike/harness/{serve.py,summarize.py,ios/NavigationUITests.swift,android/NavigationInstrumentedTest.kt}`; `.github/workflows/spike-mobile.yml` | Each variant consumes the same fixture, automation IDs, inputs, and output schema; harness sources are included by each variant's build |

The local path config uses the four **web** tab roots from the parity contract (contracts/parity.yaml), a seeded `/library/:recipeId` push, and a cook-mode presentation smoke case. Keep the fixture in Pick-a-Recipe terms; A translates those rules to Hotwire properties in its own lane. No new React routes, production path-config endpoint, or dependency on P0-8 or P0-11a. After those land, replace the fixture and emitter with their real interfaces; don't port the spike stubs.

**Minimum B:** Four lazy web tabs; one visible push/pop stack per tab; one recipe detail and a cook-mode smoke case; the existing login screen as a test fallback; native error/retry; persistent WebView storage; reload/recreate after renderer death; and durable selected-tab/current-URL recovery after app death. Retain the previous WebView on the stack so the live-back comparison is real. Toggle exactly one unattached standby WebView, preloaded to a neutral same-origin shell, never the recipe being measured. No production config cache, general routing engine, native authentication, or pool manager.

## Web seam and bridge readiness

In the spike-only build, install `spike-lifecycle.ts` before React renders. Its small interface is **propose → start → rendered → complete/fail**, correlated by visit ID with URL, action, and optional restoration ID. Expose router navigation and route-ready callbacks inside the existing React Router tree (ui/frontend/src/App.tsx); report readiness from the target content, not the outer shell or a `Suspense` fallback. Dedupe Strict Mode commits and ignore stale or cancelled visits. Route `overlayState` and native `back` through **our** `par` channel. The flag is off for normal PWA builds.

For **A only**, install `window.Turbo` synchronously from the spike bootstrap, then dispatch `turbo:load` once after the first real React commit. Implement only the pinned adapters' surface: `registerAdapter`; navigator location/restoration, `startVisit`, same-page and anchor methods; session cache methods; and the visit object's identifiers, cache query, request/history/response and cancel hooks. A link calls `visitProposedToLocation`; the native callback re-enters `startVisit`; the shim emits the adapter's start/request/render/complete callbacks around the actual router transition. Propagate a real failure to `visitRequestFailedWithStatusCode`; never report a failed route as rendered.

**Test restore first.** Map each Hotwire restoration ID to the tab-local React Router key/history index and actual scroll container. Restore the existing entry with a history delta, wait for the expected key and content, then restore scroll. Never push a duplicate to make an unknown restoration ID appear to work. Cover push, replace, back after a second push, cancellation, and missing IDs locally; verify real native callback order in the smoke run. Keep Turbo snapshots distinct from React content readiness and from native screenshots.

**Recommend no bridge queue.** At this base, `supportsComponent()` (ui/frontend/src/lib/native/bridge.ts:147) already returns false without an available transport. The remaining gap is a visible transport whose native registry isn't ready, or a UA fallback that advertises unsupported capabilities. Install the native handler **and** dispatch registry before the first load, with an explicit supported-component list. main.tsx installs `__par` before React renders. Gate native replies/events on the current document's load and JS readiness, and on first `visitRendered` when that lifecycle gate takes over. The web-to-native bootstrap signal must not depend on a native emit. If a deliberately late adapter is allowed, its availability and support checks must stay false until it can dispatch. Keep the one-reply, five-second behavior in AGENTS.md.

Register **zero** Hotwire bridge components and don't translate envelopes. A still has its second, vendor visit channel. Audit both channels against the main-frame and exact-origin rule; the reported iOS 1.3.1 `turbo` gap is a shipping blocker unless a released fix or an owner-approved, audited exact fork pin passes the check. Measure unpatched A only as an isolated diagnostic baseline. On Android, verify the overridden UA on the first request and in JS: stock UA first, Pick-a-Recipe suffix appended, with early native-mode detection (ui/frontend/index.html) and Hotwire navigation still working. An unreviewed wire exception is not a pass.

## Measurement and CI

Use the same dist, seeded recipe, user, route, chrome, viewport, and cache policy in paired runs. The harness serves the built SPA with `AUTH_MODE=local` and disposable data, seeds the user through `/api/setup` (ui/app.py:878), and signs in **inside the persistent WebView** via the real `/auth/local/login` (ui/app.py:972). Use `localhost:5006` on iOS and `10.0.2.2:5006` on Android, with spike-only HTTP allowances and exact origin checks. Disable service-worker caching for both variants during the controlled runs. Don't upload credentials, cookies, or cookie-bearing headers.

| Measure | Procedure and decision evidence |
|---|---|
| **Push-to-paint** | Use native monotonic timestamps from receipt of the actual test touch to **visible target content**: React's data-ready marker after two animation frames, no earlier than the native transition exposing it. Use signposts/Trace and video to corroborate; don't use vendor `visitRendered` as the common clock. Record first visits separately. Run ≥30 samples per condition across two alternating blocks; report p50, p90, failures, and cache state. Compare A's retained session against B cold and B one-standby. A has no added pool: **N/A**, not zero benefit. |
| **Swipe-back and RTL** | XCUITest in English and Hebrew, and equivalent Android back checks. Record start/cancel/commit, correct route, scroll and visible state, and screenshot-to-live delay. Distinguish "showed a screenshot immediately" from "restored interactive content." Capture gesture videos. |
| **Android predictive back** | On API 35 and 36 with gesture navigation verified, send web `overlayState`. Test open-overlay commit, open-overlay cancel, and no-overlay stack pop. Log start/progress/cancel/commit; assert only commit sends `back`, overlay closes before any pop, and a second gesture pops. Report actual progress animation separately from correct commit behavior. |
| **Liquid Glass** | Match tab/nav chrome on both iOS variants. With `.automatic`, compare screenshots and `adjustedContentInset` against CSS safe-area probes and top/bottom content bounds, in both languages and on the cook screen. Verify scroll-under, no obscured controls, and no doubled padding from `viewport-fit=cover`. |
| **Four-tab memory** | Visit all four web tabs, return to the same screen, settle, and record view/process counts, including any eager Hotwire modal sessions. Report attributable iOS app/WebKit RSS and Android app/WebView PSS separately. Take the same measurement with B's standby retained; don't compare absolute memory across OSes. |
| **Recovery and cookies** | Test renderer death and full app relaunch separately: verify route, selected tab, and bridge reattachment. For cookie persistence, verify the relevant network PID actually dies and changes while the app stays up; reload and check authenticated `/api/me` (ui/app.py:1941) **without re-login or cookie reinjection**. Target only a PID attributed to the test simulator. Android force-stop is an app-restart proxy, **not** a network-process kill; if the runner exposes no independently killable network process, mark the exact case unmeasured. |
| **Errors and private API** | Inject an HTTP 500 and a connection failure; assert the native error view appears and Retry returns to the same route. Audit pinned sources and scan the compiled iOS binaries for private symbols/selectors, reviewing matches manually; check Android for hidden APIs and unsupported WebView hooks. Keep test-only fault injection out of shipping code. |

**Proposed pool gate, to freeze before sampling:** choose size **one** for a platform only if it improves p90 by **both ≥75 ms and ≥20%**, the gain holds in both blocks, and the four-tab memory delta is **≤32 MiB** with no correctness regression. Otherwise choose **no pool** for P1-4/P1-8 on that platform. These are decision thresholds for simulator/emulator evidence, not device performance claims.

`spike-mobile.yml` has `profile: smoke|full`, read-only permissions, the spike ref guard, timeouts, and no release secrets. Use these four jobs:

| Job | Work and artifacts |
|---|---|
| `web` | Ubuntu, Node 22: lockfile install, shim tests, type-check/build once. Upload `frontend-dist` with source SHA and checksum, plus test/build logs. |
| `ios` | `macos-26`: preflight the expected Xcode 26.6 / iOS 26.5 runtime, pin XcodeGen 2.49.0, use an iPhone 17 simulator if available, and run A then B with fresh app data on the same runner. Unsigned `xcodebuild test`, `CODE_SIGNING_ALLOWED=NO`, no parallel simulator tests during process measurements. Upload CSV/JSON, `.xcresult`, signposts, logs, screenshots, and `simctl` videos. |
| `android` | Ubuntu/KVM, fail-fast disabled, API **35 and 36** `google_apis` x86_64 matrix via a pinned emulator-runner action. JDK 17; build both variants, verify gesture mode, run A then B on the same AVD with app state reset between variants. Upload CSV/JSON, test XML, Trace/logcat, meminfo, screenshots, and screen recordings. |
| `summarize` | Run even on failure. Validate artifact schemas, aggregate paired results, and publish `summary.json`, `summary.csv`, and a run summary with links to evidence. Never convert absent samples into passes. |

Each lane initializes a manifest and CSV before provisioning and uploads with `always()`. Include source SHA, versions, device/runtime/WebView revision, scenario, variant, pool state, locale, attempt, outcome, and reason. If boot fails, upload the failure and logs rather than inventing screenshots or samples.

**Local Linux:** install JDK 17 and Android command-line tools under `$HOME` in the implementation phase; install platform 35/build tools and run each Gradle wrapper's `assembleDebug` and unit tests. Run frontend `npm test` and the build, plus fixture/auth and artifact-parser checks. **Hosted only:** unsigned iOS builds and simulator tests; KVM Android instrumentation, gestures, memory, process and video captures. This container has no Mac or KVM.

## One-week schedule and ADR

| Day | Exit criterion |
|---|---|
| **1** | Owner approves push and workflow placement. Freeze product gates, version pins, fixtures, and file ownership. Decide whether a maintained iOS Hotwire fork is acceptable; otherwise unpatched A is evidence only. |
| **2** | Build lanes in parallel. Prioritize Hotwire restore, first-load UA/channel checks, and B's cold/standby toggle. Integrate after local checks; keep P0 dependencies stubbed. |
| **3** | **Run 1: smoke**, all lanes, a few samples. Verify runtime inventory, real sign-in, artifact uploads, restore and predictive-back callback order, and whether network-process attribution is possible. |
| **4** | Fix only decision-blocking defects. **Run 2: full** on one frozen SHA; retry failed infrastructure jobs only if necessary. |
| **5** | Review gesture videos with the owner, record missing evidence explicitly, and get sign-off on the docs-only PR. If a hard requirement remains unproven, record a provisional choice and the specific missing evidence rather than claiming a pass. |

The deliverable is ADR 0001: Mobile navigator (docs/adr/0001-mobile-navigator.md), plus a compact measurement summary in the same docs PR, under ~600 lines. Include:
- **Decision and consequences:** A (~0.8–1.2k native glue LOC/platform plus 300–450 TS and vendor code) versus B (~1.6–2.1k native LOC/platform plus tests). Name hard failures, tradeoffs, per-platform pool **yes/no and size**, and owner sign-off.
- **Evidence and pins:** methods, sample counts, numbers, run links, and limitations; exact Hotwire versions or **none**, actual Xcode/runtime, iOS deployment target **18**, and Android AGP/Kotlin/Gradle/JVM/`compileSdk`/**minSdk 29**. Record any evaluated web bridge package as **not shipped** if no components are registered.
- **Compatibility and exit:** record readiness/no queue, the iOS channel and Android UA disposition, and the production capability transition. The current contract is level 1; introducing the typed lifecycle/overlay wire payloads in production needs the next capability level, expected **2** if not already allocated by P0-11a. Gate with `since`, regenerate the bridge types, and retain the documented 90-day/minimum-build compatibility window. Define what would reopen the choice, such as a fixed upstream release or failed physical-device validation. Discard spike code.

**Owner decisions:** Before running, confirm whether screenshot-first back is acceptable, whether predictive back requires continuous animation or just correct overlay consumption, and whether simulator-only iOS evidence is enough to choose. Before sign-off, decide whether to accept undocumented Turbo/React Router restoration dependencies and Swift 5 mode, whether an iOS fork is maintainable, and whether the proposed pool thresholds and any unmeasured cookie case are acceptable. A trust-rule failure is not offset by a faster transition.

## Coordinator corrections (override the plan above)

1. **CI placement.** `workflow_dispatch` only works for a workflow on the default branch, but a `push` trigger works from the pushed branch's own workflow file. `.github/workflows/spike-mobile.yml` therefore triggers on `push: branches: [spike/p1-0-navigator]` (plus `workflow_dispatch`, harmless). `profile` defaults to `smoke` and is switched by committing `smoke` or `full` to `mobile/spike/shared/profile`. No change to `ci.yml` or any other existing workflow, and no fork or scratch repository.
2. **Pins.** Hotwire iOS exactly 1.3.1 (SPM); Android `dev.hotwire:core` and `dev.hotwire:navigation-fragments` 1.4.1. Android B and the harness use the toolchain Hotwire Android 1.4.1 builds with: AGP 8.13.2, Kotlin 2.3.0, Gradle 9.2.0, JVM 17, `compileSdk` 35 or later, `minSdk` 29. iOS: XcodeGen 2.49.0, `macos-26` runner, Xcode 26.6 at `/Applications/Xcode_26.6.app`, iPhone 17 simulator on iOS 26.5, deployment target 18.0.
3. **Shared harness sources** are consumed without edits: iOS variants list `../harness/ios/*.swift` in their own `project.yml`; Android variants add `../harness/android` as an `androidTest` source directory in their own `build.gradle.kts`. The contract (automation IDs, scenario IDs, metrics columns, launch arguments, per-variant entry points) is `mobile/spike/README.md`.
4. **Partial variants.** The `ios` and `android` jobs skip a variant whose directory has no project file and record it as `absent` in the manifest, never as a pass.

### Trigger audit (re-verified at 785a6ae)

A push to `spike/p1-0-navigator` starts only `spike-mobile.yml`:

| Workflow | Triggers | Fires on a spike push? |
|---|---|---|
| `ci.yml` | `pull_request` to main, `push` to main, `workflow_dispatch` | No |
| `deploy.yml` | `push` to main, `workflow_dispatch` | No |
| `release.yml` | `workflow_run` of `CI` completing, `workflow_dispatch` | No: CI does not run, so nothing completes |
| `release-apk.yml` | `release: published`, `workflow_dispatch` | No |
| `yt-dlp-update.yml` | `schedule`, `workflow_dispatch` | No |

So a spike push cannot build or push the image, deploy to srv2, tag a release or build the APK. No pull request is opened from the branch, so the `pull_request` trigger never applies. `spike-mobile.yml` has `contents: read`, uses no secrets, and every job also checks `github.ref == 'refs/heads/spike/p1-0-navigator'`.

### Upstream adapter facts the lanes rely on

Read from the pinned sources: hotwire-native-android 1.4.1 (`56e02c8`) and hotwire-native-ios 1.3.1 (`dbc4fc0`). The Turbo shim is coded and tested against the Android adapter only. **Compatibility with the iOS 1.3.1 adapter was not checked**: the iOS points below come from reading its source before iOS was parked, and are kept for when it resumes.

- iOS injects `turbo.js` as a `WKUserScript` at `.atDocumentEnd`, main frame only. Android injects it with `evaluateJavascript` from `onPageFinished`. Both call `setup()` at once if `window.Turbo` exists, otherwise wait for `turbo:load` (iOS gives up after 30 s, Android after 4 s, with `turboIsReady(false)` and `pageLoadFailed`).
- iOS `ScriptMessageHandler` for the `turbo` channel forwards every message with no `frameInfo.isMainFrame` or `securityOrigin` check. Only the script injection is main-frame-only, so any frame that can reach `webkit.messageHandlers.turbo` can drive the session. That is the reported gap, and it fails the AGENTS.md rule.
- Android `JavascriptChannel` registers with `addWebMessageListener(..., setOf("*"))` but gates each message in `receive()` on `isMainFrame` and `isTrustedForNativeAccess(sourceOrigin)`. The default `OriginTrustPolicy` trusts the origins in `Hotwire.config.registeredOrigins`, so the Android A lane registers exactly `http://10.0.2.2:5006` and shows that an iframe or another origin is refused.
- iOS starts a `restore` visit when a swipe-back begins (`visitableViewWillAppear`), cancels it if the swipe is abandoned, then restores the top screen again. The shim has to restore forward as well as back.
- Both adapters call `issueRequest`, `changeHistory` and `loadCachedSnapshot` themselves, synchronously, from `visitStarted`. Native only calls `visitLocationWithOptionsAndRestorationIdentifier`, `cancelVisitWithIdentifier`, `cacheSnapshot` and `clearSnapshotCache` (iOS), plus `visitRenderedForColdBoot` and `restoreCurrentVisit` (Android).

## Changes from the plan

Recorded by lane 0 (web, fixtures, UI drivers, CI).

### Scope: Android first, iOS parked (owner, 2026-12-02)

- The spike decides the **Android** navigator only. Only `android-hotwire` and `android-navigator` are built next.
- `spike-mobile.yml` has jobs `web`, `android` (API 35 and 36) and `summarize`; there is no `ios` job, and `harness/ios/NavigationUITests.swift` was not written. The XcodeGen 2.49.0 zip was downloaded before the change (SHA-256 `ae5598b33a19ad1e23e775d6648f97375c3529c970905f489358a21055b65e53`), for whenever an iOS job returns.
- Liquid Glass, iOS swipe-back, iOS memory and the WebKit network-process cookie case are in `scenarios.json` with status `deferred-ios`. The metrics schema is Android-only (`platform: android`, outcome `deferred-ios` available).
- The Turbo shim targets the Android 1.4.1 adapter. The iOS 1.3.1 adapter was not checked (see above). Swift 5 mode, the iOS fork question and simulator-only iOS evidence stay open with iOS.

### Contract alignment with P0-11a (coordinator, 2026-12-02)

P0-11a's navigation seam (`feat/p0-11a-navigation-seam` at `6880be5`, read with `git show`, not merged) defines the wire, and the stub matches it exactly, so P1-3 can drop the stub with no renames:

- `contracts/bridge-contract.json` on the spike branch has P0-11a's root `events` section verbatim (typed `visitProposed {path, action}`, `visitStarted`/`visitRendered`/`visitCompleted {path}`, `overlayState {open}`, inbound `navigate {path, action?}`), with `bridge-types.ts` regenerated and P0-11a's one-line fix to `bridge.test.ts`. The components section stays as on `785a6ae`; P0-10b's `page/title` is not needed by the spike. The spike gates the wire on app mode, validates paths with P0-11a's `localPath` rules, honours `data-native-ignore`, treats a same-path replace as the same visit, and answers `refresh` with `refreshDone` after invalidating queries.
- The stub's richer data (visit IDs, outcomes, restoration IDs, restore reports, timings) goes only to `window.__parSpike.events`, which the native lanes read with `evaluateJavascript`. Nothing extra goes on the wire.
- **Conflicts with what the spike needs, for P1-3 to decide:**
  1. *No failure event.* P0-11a has no way to say a visit failed. The spike sends `visitStarted` and nothing else for a failed or cancelled visit (P0-11a's marker likewise posts nothing for a superseded location), so B only learns of document-level failures. `missing_route` measures this gap. Turbo's channel does carry failures to A (`visitRequestFailedWithStatusCode`).
  2. *Different readiness.* P0-11a posts `visitRendered` one frame after the location commits. The spike posts it once the target route reports its content ready, after two frames, as this plan requires. Same names and shapes, later and stricter timing; P1-3 has to choose which semantics ships.
  3. *Stale content counted as ready.* The recipe page uses `placeholderData: keepPreviousData`, so moving from one recipe to another first shows the previous recipe. The spike's fixture ignores placeholder data; P0-11a's marker would report that frame as rendered.
  4. *Turbo identifiers.* P0-11a has no visit or restoration IDs. The shim keeps them on the Turbo channel only, so there is no conflict on `par`. To avoid two proposals per tap in A, `visitProposed` is not sent once a Hotwire adapter has registered.
- P0-10b: in app mode only `overscroll-x` is disabled, and Android also gets `overscroll-y: none` through `html[data-platform='android']`. That CSS is not on this branch, so the spike measures with the base CSS.
- P0-9's handoff (`POST /api/mobile/web-session`, then native loads `/auth/app-session?code=&next=`) is not on this branch's server, so the harness signs in through the real form inside the WebView, as the plan says. `/auth/*` stays out of the WebViews.

### Other departures

- **Extra web files.** `ui/frontend/src/lib/native/spike-ui.tsx` holds the React side (router callbacks, fixture component, overlay, refresh), so `spike-lifecycle.ts` and `turbo-shim.ts` stay React-free and testable under `node --test`. `ui/frontend/src/lib/native/spike-fakes.ts` is the fake router history and view both test files share.
- **Integration points.** Besides `main.tsx` and `App.tsx`, the fixture route components are the four tab roots (`home-page`, `library-page`, `planner-page`, `shopping-page`), `recipe-page`, `cook-mode-page` and `login-page` (stable `aria-label`s on the form, spike builds only). Normal builds contain none of the spike code: the strings `par.ready`, `__parSpike` and `turbo:load` are absent from the normal `dist`.
- **Spike-only text** is English and Hebrew inline in `spike-ui.tsx`, not in the locale files, since none of it ships.
- **`window.Turbo` timing.** It is defined before React renders but reads as `undefined` until the first visit settles, then `turbo:load` fires. Android injects `turbo.js` at `onPageFinished` and registers at once if Turbo exists, so exposing it earlier would send `pageLoaded` before the content is ready. If the first route fails, Turbo is still exposed (so later visits work), and the failure reaches native only through the diagnostics.
- **Restore semantics.** A native restore moves through React Router history to the entry holding that restoration ID, waits for its key and content, then restores the scroll of the route's real scroll container (the app shell pane or the document). An unknown, empty or stale ID, or one whose entry shows another path, **replaces** the current entry and is reported `missing-id` or `path-mismatch`. It never pushes. Real Turbo pushes a new entry for a native restore; the shim deliberately does not. A same-path replace by the page itself (Library syncs its query on mount) keeps the entry's ID and scroll and does not cancel a visit in flight; the headless check below found this one.
- **No Turbo snapshots.** `hasCachedSnapshot()` is always false; `cacheSnapshot` and `clearCache` are counted no-ops.
- **Callback order.** Android's adapter delivers `visitStarted, visitRequestStarted, visitRequestCompleted, visitRequestFinished, visitRendered, visitCompleted`, as real Turbo does.
- **Cached routes.** A visit to a route whose data React Query has cached renders from the cache. A failed background refetch then shows the error after the visit has rendered. That is a later page error, not a visit failure.
- **Fault injection** lives only in `serve.py` (`/__spike/faults`: one-shot HTTP status or dropped connection, per document or API path). The variants carry only a harness hook, `par_harness_kill_renderer`, which loads `chrome://crash`.
- **Offline seeding.** `serve.py` turns off the Open Food Facts lookup in its own process, so seeding makes no outside requests.
- **Measurement split.** `push_to_paint` is timed in English, every block and pool state, with the pool order alternated between blocks. Hebrew covers `back_restore` and `predictive_back`. Each test method runs in its own `am instrument`, so every method is a cold process start; the first sample after launch is `cache: first`.
- **Network-process cookies on Android.** The harness looks for a separately killable network process attributed to the app and records `network_process_kill` as `unmeasured` either way (killing one needs root). `force_stop_proxy` is measured.
- **CI.** `profile` comes from `mobile/spike/shared/profile`. The android job builds each present variant before booting the emulator, skips the emulator when nothing was built, and marks variants `absent` or `build_failed`, never passed. `summarize` reports every expected scenario as passed, failed, partial, missing, absent or `deferred-ios`. The pool gate is applied per API level, and the Android decision is undecided if 35 and 36 disagree.
- **Not compiled here.** `harness/android/NavigationInstrumentedTest.kt` could not be compiled without a variant (no Android SDK or variant Gradle project in this container); its first compile happens in a lane.

### Verification by lane 0 (local, 2026-12-02)

- `npm ci && npm run build && npm run lint && npm test` (flag off): pass, 141 tests; `npx tsc -p tsconfig.test.json --noEmit`: pass. `VITE_PAR_SPIKE=1` build: pass.
- `python -m pytest tests/ -q` (the contract change touches `tests/test_parity_contract.py`): 819 passed.
- Headless Chromium 159 (Playwright, outside the repo) against `serve.py` and the spike build: 15/15. It used the real hotwire-native-android 1.4.1 `turbo.js` injected after load, and a fake `ParBridge` with the app user agent. It checked registration and `pageLoaded`, proposal, the advance callback order around a real React Router push, restores back and forward without a push, a 600 px scroll kept across recipe → recipe → restore, an API 500 reaching `visitRequestFailedWithStatusCode(500)`, B's exact wire, inbound `navigate`, overlay and `back`, the failed-route gap, and no service worker.
- `serve.py`: started, seeded through `/api/setup`; curl sign-in through `/auth/local/login`, then authenticated `/api/me`; document 500 and dropped API connection (curl exit 52) each fired once; no cookies or passwords in `requests.jsonl`.
- `summarize.py`: init, set, variant, collect (rejects an invalid sample), finish, validate (with and without jsonschema), aggregate on synthetic samples, and `check-contract` with 0 problems.
- `actionlint` 1.7.12 (with shellcheck) on `spike-mobile.yml`: clean; `shellcheck` on `run-android.sh`: clean. All shared JSON parses; `metrics.schema.json` is a valid 2020-12 schema.

## Rebase onto main and smoke-run triage (2026-12-02)

### Rebased onto `9927f3e`

Phase 0 is merged, so the branch was rebased (linearly, the two lane merges
flattened) onto `origin/main` `9927f3e`. What main now provides replaced the
spike's stubs:

| Spike stub | Replaced by main's | Notes |
|---|---|---|
| Copied P0-11a root events in `contracts/bridge-contract.json`, regenerated `bridge-types.ts`, `bridge.test.ts` fix | Main's contract (`api_level` 1) and generated types | Dropped; `node scripts/gen-bridge.mjs` reproduces main's file byte for byte |
| `localPath` and the server-path list in `spike-lifecycle.ts` | `localPath` / `isServerPath` in `lib/native/navigation.ts` | `eligibleLink` (Turbo only) uses `isServerPath` |
| `visitProposed` from the spike's click listener (`followLink`, B) | `AppLink` and `installClickInterceptor` (`proposeVisit`) | The spike listener now only hands links to Turbo once a Hotwire adapter registers, and prevents default so main's seam does not also propose |
| Inbound `navigate` and `back` handlers | `installNavigation` | A native `navigate` is now tracked as an untracked visit (`source: "web"` in diagnostics) |
| `refresh` → `refreshDone` in `spike-ui.tsx` | `installNavigation`'s refresh | |
| `overlayState` posted by the lifecycle | Main's overlay stack (`pushOverlay`) | The spike overlay registers there; native `back` closes it through `closeTopOverlay` |
| Spike-only service-worker removal in `main.tsx` | Main's native-mode removal | The spike build also removes it in a plain browser (`isNativeApp() \|\| SPIKE`) |
| Fixture links as router `Link` | `AppLink` | |

Kept, on top of main: the lifecycle's `visitStarted`/`visitRendered`/
`visitCompleted` with content-ready timing (conflicts 2 and 3 above still stand
for P1-3) and the Turbo shim. In a spike build `NativeNavigationHost` and
`RenderedMarker` post no visit events (`VISITS_ON_WIRE`), so B's push-to-paint
clock sees one `visitRendered` per visit, after content. The flag-off build
differs from main's only in chunk layout (`AppLink` becomes a shared chunk,
about 1 KB of import glue) and three unused Tailwind classes from
`spike-ui.tsx`; no spike strings ship.

New gap found while rebasing: in A, `appNavigate` (cook-mode exit, the redirect
after delete) calls `proposeVisit`, which posts `visitProposed` on `par` and
skips the router. A acts only on Turbo proposals, so those programmatic
navigations do nothing in A. The harness never uses them; production A would
need `appNavigate` to go through Turbo's `visitProposedToLocation`.

### Smoke run 1 ([46931266242](https://github.com/pickeld/pick-a-recipe/actions/runs/46931266242))

Every job was green but 2/16 (A) and 2/18 (B) methods passed. Causes:

1. **Sign-in never ran.** The ready markers are `sr-only` spans; UiAutomator
   skips Chromium nodes that are not visible to the user, so `par.ready.login`
   was never found and the form was never filled (no `POST /auth/local/login`
   in the server log). Every later scenario needing a session cascaded.
   Fix: sign-in now tries the real P0-9 handoff from the driver (README "The
   server"; see run 2 for why it falls back to the form), and the driver reads web state with `evaluateJavascript` in the
   visible WebView instead of the accessibility tree, tapping with UiAutomator
   at the element's centre. The fixture bar is fixed to the viewport so its
   links stay on screen after a scroll. `signin` fails loudly with the
   server's last 40 requests; `run-android.sh` raises a CI error and a summary
   note.
2. **A's status was unreadable.** Every A status read was empty (`tab=` `path=`,
   probe `-1`), so A's `channel_audit` positive control and `app_relaunch`
   failed for that reason alone. The driver now reads `par_harness_status`
   from the view in-process.
3. **B's `app_relaunch` showed `/login`**: the right tab, but signed out, the
   sign-in cascade again. `cookie_persistence` failed for the same reason.
4. **Samples counted twice.** `summarize.py aggregate` read both a lane's
   `samples.jsonl` and its `server/` copy. It now dedupes, and `summary.md`
   lists notes and every failed sample with its reason.

### Smoke run 2 ([46971440999](https://github.com/pickeld/pick-a-recipe/actions/runs/46971440999))

A's status is readable now (its `channel_audit` passes on both API levels),
and the driver finds the ready markers through `evaluateJavascript`. Sign-in
still failed, loudly: mobile login and the code mint answered 200, but
`/auth/app-session` redirected to `/login`, and the server logged "app session
handoff refused: not started by the app". Chromium sends `Sec-Fetch-*` only to
potentially trustworthy origins (HTTPS, `localhost`), and `http://10.0.2.2` is
neither, so the request carries no `Sec-Fetch-Site` and the login-CSRF check
refuses it.

**Production finding for P0-9 (not fixed here):** the same check refuses every
app sign-in to a server reached over plain HTTP at anything but `localhost`,
for example a self-hosted install at `http://192.168.1.10:5006`. The comment
in `auth_app_session` assumes only WebViews too old for the apps omit the
header. AGENTS.md already warns that `SESSION_COOKIE_SECURE` breaks plain
HTTP; this is a second, independent break. Options for the owner: require
HTTPS for the app, accept a missing header when the request also carries the
app user agent and no `Origin`/`Referer` (weaker), or move the code into a
POST the page cannot forge.

*Fixed on main by #120 (`d50e3bf`):* the app adds `X-PAR-Handoff: 1` to the
load, and `Sec-Fetch-Site`, when present, must still be `none` or
`same-origin`. The spike uses it from run 5 on (below).

The spike therefore keeps recording the handoff as its own scenario,
`web_session_handoff`, expected to fail on this origin, and `signin` falls back
to the real form in the app's WebView (Option A): native value setter and
`input` events, submit half a second later once React has the state, then the
page's `fetch('/api/me')` must answer 200. `cookie_persistence` now checks
`/api/me` from the page too. Measuring through `adb reverse` on `localhost`
would let the handoff pass, but it changes every request's network path and
makes the page a secure context, which production plain-HTTP servers are not.

### Smoke run 3 ([46984645881](https://github.com/pickeld/pick-a-recipe/actions/runs/46984645881), API 35 rerun once)

The first attempt's API 35 job never booted: the emulator runner's system
image download was corrupt ("Error reading Zip content"). Rerunning only the
failed jobs on the same SHA gave API 35 data.

Sign-in works on every job, through the form fallback; the handoff fails as
expected. B passed 16/18 methods on both API levels and A 10/16 (API 35) and
12/16 (API 36). B's relaunch restores planner with the recipe on top, and
`/api/me` answers 200 after force-stop. B push-to-paint, smoke (3 repeat
samples, one block, so not decision evidence):

| API | Pool | first (ms) | repeat p50 (ms) | repeat p90 (ms) |
|---|---|---|---|---|
| 35 | off | 2920 | 1917 | 2114 |
| 35 | standby | 2559 | 807 | 1314 |
| 36 | off | 2041 | 1619 | 2122 |
| 36 | standby | 2367 | 742 | 795 |

The gate's memory delta counted only the app process (`app_pss_mib`), but a
standby WebView's page lives in the shared renderer process. `summarize.py`
now sums app and renderer PSS (`memory_metrics` in `scenarios.json`); the
thresholds are unchanged. With that, the standby costs −0.9 MiB (API 35) and
+13.7 MiB (API 36; +2.4 app, +11.2 renderer), and the smoke gate reads "pool
size one" on both levels. One block of three samples is not evidence, and
`summary.md` now says so for a smoke run; the full profile's two blocks decide.
The ADR should state that the 32 MiB limit was applied to app plus renderer.

What still failed, and what changed after the run (not yet run in CI):

- **A drops a tap that lands before Hotwire's adapter registers.** The ready
  marker appears when the route renders; Turbo is exposed and `turbo.js`
  registers a moment later. A tap in that window went to main's seam, which
  posts `visitProposed` on `par`, and A ignores it. Every A method that taps a
  recipe right after opening a tab failed this way (`pushToPaint`,
  `predictiveBack`, `cookPresentation`, and on API 35 `rendererDeath` and
  `appRelaunchPrepare`). A real user can hit the same window. The spike now
  holds the latest such tap when `window.TurboSessionChannel` exists (A only)
  and proposes it right after the adapter's setup, so the wait counts in
  push-to-paint. Production A would need the same.
- **A's error cases never failed the visit.** The app's queries retry once, so
  the one-shot API fault was masked; A's visit fetches only the API. The API
  fault is now armed three times.
- **B's error view flashed and went.** WebView calls `onReceivedHttpError` with
  the response headers, before `onPageStarted`, which reset the failure, so
  `onPageFinished` removed the error view. B now keeps a failure for the URL
  it is starting. The driver now requires the error view to still be shown
  1.5 s later, and taps native buttons in-process when UiAutomator does not
  list them.
- **B's Hebrew `predictiveBack`** lost the overlay after a cancelled gesture
  because the driver read the retained screen below, which stays shown at full
  size. The driver now prefers the WebView on the page the app reports, then
  the top-most. On API 35 English, one cancel gesture registered no back
  events at all (an emulator gesture miss, recorded as a failed case).
- **`missing_route`** fails for B as designed (P0-11a has no failure event). On
  API 35 its `rendered_posted` delta was also non-zero; not investigated.
- **Videos:** only the first 170 s segment was ever pulled, because `adb shell
  rm` inside the pull loop read the rest of the file list from stdin. Fixed.

### Smoke run 4 ([47019487357](https://github.com/pickeld/pick-a-recipe/actions/runs/47019487357), `a277225`)

Every job green. Sign-in passed everywhere through the form; the handoff
failed as expected ("/auth/app-session landed on /login, not /").

| API | Variant | Methods passed | Failed |
|---|---|---|---|
| 35 | A | 11/16 | `pushToPaint`, `predictiveBack` ×2, `cookPresentation`, `rendererDeath` |
| 35 | B | 17/18 | `predictiveBack` (Hebrew) |
| 36 | A | 10/16 | the same five, plus `missingRoute` |
| 36 | B | 17/18 | `predictiveBack` (Hebrew) |

Push-to-paint, smoke (one block, 3 repeat samples; not decision evidence):

| API | Variant | Pool | first (ms) | repeat p50 (ms) | repeat p90 (ms) |
|---|---|---|---|---|---|
| 35 | A | n/a | 3807 | – | – |
| 35 | B | off | 1568 | 2015 | 2163 |
| 35 | B | standby | 3236 | 1022 | 1313 |
| 36 | A | n/a | 3068 | – | – |
| 36 | B | off | 2437 | 2232 | 2284 |
| 36 | B | standby | 2289 | 562 | 592 |

Smoke pool gate: **pool size one** on both levels (standby memory delta
+1.5 MiB on API 35, +13.2 MiB on API 36, app plus renderer).

**A produced push-to-paint samples for the first time**, one first visit
per API level: the tap held before the adapter registers was proposed 0.3 s
after `pageLoaded`. Every repeat sample, and every other A method that taps a
recipe, still failed with "par.ready.recipe did not appear; at /library".
Hotwire logged no proposal for those taps, because they never reached the
WebView:

- **Hotwire covers the WebView until `visitRendered`.** Its progress view
  (opaque, `?android:colorBackground`) and its screenshot of the previous
  screen are both `android:clickable="true"`, and only `visitRendered`
  removes them. The driver reads the DOM underneath through JavaScript, so it
  saw the ready marker and tapped the overlay. On a cold boot that window is
  short (the marker to Hotwire's `visitRendered`, about 150 ms).
- **After a back, `visitRendered` never came, in English.** Hotwire restores a
  tab root to its destination's first URL, `/library?par_locale=en`, but the
  history entry with that restoration ID is `/library` (main.tsx strips the
  harness parameter). The shim reported `path-mismatch` and replaced with the
  query URL, then Library's query sync replaced it back to `/library`, which
  cancelled the Turbo visit (`navigated-away`). Hotwire got
  `visitRequestStarted` and nothing more, so the screenshot stayed over the
  WebView for the rest of the method. In Hebrew the same race went the other
  way. Reproduced in headless Chromium with the real 1.4.1 `turbo.js`.

The other failures: A's `error_offline` on API 35 (no error view); B's Hebrew
`predictiveBack`, where on API 36 neither right-edge gesture registered any
back callback and on API 35 `par.overlay.close` was not found after the
cancel; `missing_route` for B, as designed.

## The P0-9 header, and run 5 (2026-12-03)

### Rebased onto `d50e3bf`

`spike/p1-0-navigator` was rebased onto `origin/main` `d50e3bf` without
conflicts, so `serve.py` runs #120's server. Main's new `ci.yml` Android job,
`deploy.yml` and `release.yml` still cannot fire on a spike push (CI runs only
for main and pull requests; the other two follow CI's `workflow_run`). The
flag-off build again differs from main's only by the shared `app-link` chunk
(+1.6 KB), with no spike strings.

### Handoff with the header

Neither variant loads `/auth/*`. The shared driver performs the handoff in a
throwaway `android.webkit.WebView` of the app's process, with a plain
`WebViewClient` and no Hotwire session or Turbo attached. In A the load
therefore goes through `WebView.loadUrl(url, headers)` itself, never through a
Turbo visit. The driver mints one code and loads its URL twice: first
`loadUrl(url)`, which must be refused (redirect to `/login`) and leave the
code unspent, then `loadUrl(url, mapOf("X-PAR-Handoff" to "1"))`, which must
land on `/` signed in with that same code. Only that one load carries the
header, built from the code minted just before it. `web_session_handoff` now
has three pass/fail samples (`refused_without_header`,
`code_unspent_after_refusal`, `web_session_handoff`). Their reasons quote
`serve.py`'s log of each request, which now records `X-PAR-Handoff`,
`Sec-Fetch-Site` and the redirect's path. `signin`'s case names the path that
signed in, and `run-android.sh` warns when it was the form.

For production A: Hotwire 1.4.1's `Session.visit` cold-boots with
`webView.loadUrl(location)` and no headers. Once the session is ready, it
visits through Turbo's JavaScript, which makes no document request. Its
`shouldOverrideUrlLoading` also turns a cold-boot redirect into a new REPLACE
visit. So the handoff must not go through `Session.visit`: load it with
`loadUrl(url, headers)` in a WebView that shares the cookie store, as the
driver does, before the session's first visit.

Local checks with `serve.py` and curl against #120's server. Without the
header, the server answered 302 to `/login`. The same code with the header
and no `Sec-Fetch-Site` then answered 302 to `/` with a cookie. With the
header and `Sec-Fetch-Site: cross-site`, it answered 302 to `/login`. The
spent code was refused, and a new code with the header and
`Sec-Fetch-Site: none` was accepted. The code never reaches `requests.jsonl`.

### A's covered taps

- The shim ignores `par_locale` when it matches a location, so the RESTORE
  above goes back in history (`restored`) instead of replacing. A unit test
  covers it; the headless probe now renders the restore in both locales.
- The driver taps a web element only once no shown, clickable native view
  drawn above the visible WebView covers its centre. It waits up to 20 s and
  logs the wait under `PAR_DRIVER`. A user cannot tap content under Hotwire's
  opaque progress view either. The cold-boot wait counts toward the touch,
  not toward push-to-paint, which starts at the `ACTION_UP` that activates the
  link.

Local: frontend build, lint and 214 tests; both variants' `assembleDebug
assembleDebugAndroidTest testDebugUnitTest lint`; server tests, 979 passed.

### Smoke run 5 ([47024006072](https://github.com/pickeld/pick-a-recipe/actions/runs/47024006072), `ffcb536`)

Every job green. **The handoff passed on every job, and every job signed in
through it** (`signin` case `handoff`; no form fallback). The samples are the
same on API 35 and 36 for both variants:

| Case | Metric | Outcome | Reason |
|---|---|---|---|
| `no_header` | `refused_without_header` | pass | landed on /login; server: GET /auth/app-session 302 -> /login, X-PAR-Handoff absent, Sec-Fetch-Site absent |
| `header` | `web_session_handoff` | pass | same code as the refused load; landed on /; cookie set; server: GET /auth/app-session 302 -> /, X-PAR-Handoff 1, Sec-Fetch-Site absent |
| `no_header` | `code_unspent_after_refusal` | pass | the refused code signed in afterwards |

| API | Variant | Methods passed | Failed |
|---|---|---|---|
| 35 | A | 15/16 | `predictiveBack` |
| 35 | B | 17/18 | `predictiveBack` |
| 36 | A | 15/16 | `predictiveBack` |
| 36 | B | 17/18 | `predictiveBack` |

Push-to-paint, smoke (one block, 3 repeat samples; not decision evidence):

| API | Variant | Pool | first (ms) | repeat p50 (ms) | repeat p90 (ms) |
|---|---|---|---|---|---|
| 35 | A | n/a | 3572 | 1625 | 1686 |
| 35 | B | off | 1651 | 2357 | 2449 |
| 35 | B | standby | 2740 | 1616 | 2048 |
| 36 | A | n/a | 2793 | 1449 | 1506 |
| 36 | B | off | 2747 | 1925 | 1988 |
| 36 | B | standby | 2574 | 671 | 721 |

Smoke pool gate: **undecided, the API levels disagree**. API 35 says no pool:
the p90 gain of 401 ms is 16%, under the 20% threshold, and the memory delta
is +18.0 MiB. API 36 says pool size one, with a +11.7 MiB delta.

A now passes every tapping method. The driver waited 55 to 124 ms for
Hotwire's overlay to go before most taps, and 954 ms once. What still fails:

- **Some back gestures registered nothing.** In every failing
  `predictive_back` case, the counters before and after are identical, so the
  gesture never started a back callback. Three are the Hebrew right-edge
  cancel (`overlay_cancel`: A on both levels, B on API 36; B's Hebrew run
  failed in run 4 as well), and one is A's English `no_overlay_pop` on API 36.
  This looks like the driver's swipe, not the apps: the same apps pass the
  English cancel.
- **`missing_route`**: B on both levels, as designed (P0-11a has no failure
  event). A on API 36 posted a `visitRendered` for the failed route
  (`rendered_posted` true), which it did not do on API 35.
- `cookie_persistence` stays partial: `network_process_kill` is unmeasured by
  design.

### Full run ([47027695775](https://github.com/pickeld/pick-a-recipe/actions/runs/47027695775), `791a9ec`, API 36 rerun once)

The first attempt's API 36 job lost A entirely, to the emulator rather than
the app. A ran first after boot, and Android killed its process during
`signin` with "ANR in com.pickarecipe.spike.hotwire … failed to complete
startup". CPU pressure was at 90%, WebView's first load took 6 s, and Google
Play services ANR'd at the same moment. Rerunning only that job on the same
SHA gave API 36 data (samples tagged `47027695775-2`; API 35 is attempt 1).

The handoff passed on every job, and every job signed in through it: the
same three samples as in run 5, verbatim.

| API | Variant | Methods passed | Failed |
|---|---|---|---|
| 35 | A | 16/17 | `predictiveBack` |
| 35 | B | 19/20 | `predictiveBack` |
| 36 | A | 16/17 | `predictiveBack` |
| 36 | B | 19/20 | `predictiveBack` |

Push-to-paint, full profile: 15 repeat samples per block, two blocks, pool
order alternated. Each cell is block 1 / block 2, in ms.

| API | Variant | Pool | first | repeat p50 | repeat p90 |
|---|---|---|---|---|---|
| 35 | A | n/a | 1994 / 1926 | 1111 / 833 | 1285 / 1063 |
| 35 | B | off | 1895 / 1715 | 1824 / 1628 | 2151 / 2200 |
| 35 | B | standby | 2600 / 1911 | 529 / 583 | 626 / 736 |
| 36 | A | n/a | 1605 / 3395 | 1200 / 975 | 1399 / 1127 |
| 36 | B | off | 2971 / 2286 | 1690 / 2106 | 2341 / 2227 |
| 36 | B | standby | 1993 / 1817 | 581 / 551 | 767 / 707 |

**Pool gate: pool size one for Android**, on both levels and in both
blocks. API 35: p90 gains of 1525 and 1463 ms (71% and 67%), memory delta
+9.9 MiB. API 36: 1575 and 1520 ms (67% and 68%), +0.5 MiB. No correctness
regression. These are emulator numbers, not device claims. A, which has no
pool, is faster than B cold and slower than B with the standby.

Still failing:

- **Hebrew `overlay_cancel` in `predictive_back`**: A on both levels and B on
  API 36. The counters are identical before and after, so the right-edge
  cancel gesture started no back callback. It is the same failure in runs 4
  and 5 and in both apps, while the English cancel passes. That points at the
  driver's RTL cancel swipe, so the predictive-back evidence for Hebrew
  cancel is missing, not failed by the apps.
- **`missing_route`**: B's `native_error_shown` fails on both levels, as
  designed (P0-11a has no failure event). `rendered_posted` was also true for
  A on API 35 and B on API 36: a `visitRendered` was posted for a route that
  failed. Not investigated; P1-3 should check it with the failure event.
- `cookie_persistence` stays partial: `network_process_kill` is unmeasured by
  design.

### Contract issues from the lanes

| Issue | Disposition |
|---|---|
| Fresh start versus relaunch (A 2, B 1) | New extra `par.fresh`, set on every launch except `appRelaunchVerify`; both variants clear saved stacks on it |
| Tab restore per process (A 2) | Unchanged: A rebuilds only the selected tab's stack, B every tab's. The relaunch check needs only the selected tab and its top screen, so both can pass; the ADR should note the difference |
| `wire` counts (B 2) | README now states B's reading: cumulative per process, counted when the sending WebView is visible. A already counted that way |
| Scroll read after a swipe (A 1) | The driver reads `window.__parSpike.scroll()` itself, once two reads 150 ms apart agree |
| `back` envelope without an `id` (A 4) | Not blocking. Main's `__par.emit(name, data)` takes no id; AGENTS.md's id rule applies to messages, not emits |
| Hotwire's OkHttp request on a status-0 failure (A 5), `par_locale` lost over a redirect (A 6, B 8), `title_key` `nav.extract` (B 9), hidden-API recording (B 10), clock before API 35 (B 11) | Noted, not blocking |

### Open questions for the ADR (Phase 0 follow-ups, not fixed here)

- Should cook-mode exit and the redirect after deleting a recipe pop the native
  stack instead of advancing? Today both propose an advance (`AppLink` or
  `appNavigate`), so B shows the recipe as a new screen rather than returning
  to the one under cook mode, and A does nothing for `appNavigate` (see the gap
  above).
- Pressing Escape on cook mode's ingredients sheet also exits cook mode (an
  existing bug): the sheet and the page both handle the key.
