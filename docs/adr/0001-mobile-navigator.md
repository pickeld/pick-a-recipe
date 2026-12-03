# ADR 0001: Mobile navigator

## 1. Status

**Proposed — awaiting owner sign-off.**

- Date: 2026-12-03
- Deciders: pickeld (owner). Evidence prepared by the P1-0 spike (card P1-0).
- Scope: **Android only.** iOS is deferred by owner decision of 2026-12-02;
  section 5 records what the spike learned about it.

## 2. Context

The native apps show every web route as a native screen, with one stack per
tab. A web link proposes a visit, the path configuration (P0-8) decides
whether it pushes, switches tab, presents or replaces, and back pops. The web
side (P0-11a) is merged at bridge `api_level` 1: `visitProposed`,
`visitStarted`, `visitRendered`, `visitCompleted`, `overlayState`, and
inbound `navigate`, `back` and `refresh` on `par`.

P1-0 had to pick the native half:

| Option | What it is |
|---|---|
| **A: Hotwire Native** | `dev.hotwire:core` and `dev.hotwire:navigation-fragments` 1.4.1. Hotwire drives one WebView per tab through the Turbo JavaScript adapter. Our SPA does not use Turbo, so a web-side **turbo-shim** (`window.Turbo` over React Router) answers Hotwire's adapter calls. `par` stays as a second channel for our own events. |
| **B: in-house navigator** | One activity, a bottom navigation bar, a child `FragmentManager` back stack per tab, and one retained WebView per screen. Routing reads our path configuration and the `par` events directly; there is no Turbo. |

The spike (`spike/p1-0-navigator`, final commit `6c67210`, measured at
`791a9ec`) built a thin prototype of each: four lazy tabs, recipe pushes,
full-screen cook mode, overlay-aware predictive back, a native error view,
renderer-death recovery and relaunch restore. One shared harness drove both:
one spike build of the SPA, a Flask server with seeded data and fault
injection, one UiAutomator driver and one summarizer, on CI emulators at API
35 and 36 (`google_apis`, x86_64, gesture navigation). The plan and every
run's fixes are in `docs/plans/p1-0-navigator-spike.md` on that branch.

Main Kotlin, without tests or harness: A 1,241 lines, B 1,205. A also needed
`turbo-shim.ts` (263 lines plus 395 of tests). Size is not the deciding factor.

## 3. Evidence

All numbers below are from **Android emulators on CI runners**, not devices.
The full run has small samples: 15 repeat push samples per block in two blocks,
one first-visit sample per block, and **one sample per case** for everything
else. Treat single samples as pass/fail evidence, not as timings to compare
closely.

### Runs

| Run | Profile, commit | Role |
|---|---|---|
| [47027695775](https://github.com/pickeld/pick-a-recipe/actions/runs/47027695775) | full, `791a9ec` | **Decision evidence.** API 35 is attempt 1; API 36 is attempt 2, rerun once after the emulator killed A during sign-in ("ANR … failed to complete startup", CPU at 90%). |
| [47024006072](https://github.com/pickeld/pick-a-recipe/actions/runs/47024006072) | smoke 5, `ffcb536` | First run where the P0-9 handoff passed on every job |
| [47019487357](https://github.com/pickeld/pick-a-recipe/actions/runs/47019487357) | smoke 4, `a277225` | Found Hotwire's views covering taps and the `par_locale` restore mismatch |
| [46984645881](https://github.com/pickeld/pick-a-recipe/actions/runs/46984645881) | smoke 3, `7543c37` | First run with working sign-in (form fallback); API 35 rerun once for a corrupt system image |
| [46931266242](https://github.com/pickeld/pick-a-recipe/actions/runs/46931266242) | smoke 1, `b11012c` | Harness bring-up; 2 methods passed per job |

Smoke runs use one block of 3 samples and are not decision evidence.

### Methods passed in the full run

| Job | A (Hotwire) | B (in-house) | Failed method in both |
|---|---|---|---|
| API 35 | 16/17 | 19/20 | `predictiveBack` |
| API 36 | 16/17 | 19/20 | `predictiveBack` |

B has three more methods because it runs `pushToPaint` per block and pool
state (4 against A's 2) and `tabsMemory` per pool state (2 against 1).

Devices: `sdk_gphone64_x86_64`; WebView 124.0.6367.219 on API 35 and
133.0.6943.137 on API 36. Toolchain: AGP 8.13.2, Kotlin 2.3.0, Gradle 9.2.0,
JDK 17, `compileSdk` 36, `minSdk` 29.

### Push-to-paint

From the `ACTION_UP` on a recipe link to the later of the native transition
ending and the web's `visitRendered`, posted only once the route's content has
painted. English; **block 1 / block 2**, in ms. B "standby" keeps one
unattached WebView with the SPA loaded; A has no pool (n/a, not zero benefit).

| API | Variant | First visit | Repeat p50 | Repeat p90 |
|---|---|---|---|---|
| 35 | A | 1994 / 1926 | 1111 / 833 | 1285 / 1063 |
| 35 | B, pool off | 1895 / 1715 | 1824 / 1628 | 2151 / 2200 |
| 35 | B, standby | 2600 / 1911 | 529 / 583 | 626 / 736 |
| 36 | A | 1605 / 3395 | 1200 / 975 | 1399 / 1127 |
| 36 | B, pool off | 2971 / 2286 | 1690 / 2106 | 2341 / 2227 |
| 36 | B, standby | 1993 / 1817 | 581 / 551 | 767 / 707 |

No sample failed. Per B's logcat, 30 standby pushes per API level ran as an
in-router `navigate {action: replace}` in the loaded standby and 2 as a full
load. No variant meets the 300 ms target here; no device was measured.

### Pool gate

Frozen before sampling: size one only if the standby improves repeat p90 by
both ≥ 75 ms and ≥ 20 % in every block, the four-tab memory delta is ≤ 32 MiB
(app PSS plus WebView renderer PSS), and nothing regresses.

| API | Block | p90 off (ms) | p90 standby (ms) | Gain | Memory delta | Result |
|---|---|---|---|---|---|---|
| 35 | 1 | 2151 | 626 | 1525 ms, 71 % | +9.9 MiB | holds |
| 35 | 2 | 2200 | 736 | 1463 ms, 67 % | | holds |
| 36 | 1 | 2341 | 767 | 1575 ms, 67 % | +0.5 MiB | holds |
| 36 | 2 | 2227 | 707 | 1520 ms, 68 % | | holds |

**Gate result: pool size one for Android**, on both API levels, no
correctness regression. The memory delta is one sample per API level.

Four-tab memory after visiting every tab (one sample each, MiB):

| API | Variant | App PSS | Renderer PSS | Total | WebViews | Processes |
|---|---|---|---|---|---|---|
| 35 | A | 134.1 | 84.8 | 218.9 | 4 | 3 |
| 35 | B, off | 121.3 | 90.3 | 211.7 | 4 | 3 |
| 35 | B, standby | 124.2 | 97.4 | 221.6 | 5 | 3 |
| 36 | A | 155.9 | 122.7 | 278.6 | 4 | 2 |
| 36 | B, off | 147.5 | 122.5 | 270.0 | 4 | 2 |
| 36 | B, standby | 146.9 | 123.5 | 270.5 | 5 | 2 |

### Predictive back and the web overlay

In brackets, the back-progress callbacks seen: 0 means no predictive
animation. Only a committed gesture with the overlay open may send `app/back`.

| Case | Locale | A, API 35 | A, API 36 | B, API 35 | B, API 36 |
|---|---|---|---|---|---|
| Overlay open, commit: closes overlay, stays on screen | en | pass (47) | pass (39) | pass (30) | pass (29) |
| | he | pass (37) | pass (29) | pass (33) | pass (29) |
| Overlay open, cancel: stays open, no `back` sent | en | pass (77) | pass (72) | pass (54) | pass (61) |
| | he | **no data** | **no data** | pass (54) | **no data** |
| Second gesture after the overlay closed pops | en | pass (42) | pass (34) | pass (68) | pass (64) |
| No overlay: gesture pops the stack | en | pass (**0**) | pass (**0**) | pass (36) | pass (33) |

The three "no data" cells are `predictiveBack`'s only failures: the back
counters are identical before and after, so the right-edge cancel swipe never
started a callback in either app. Smoke runs 4 and 5 did the same while the
English cancel passed, which points at the driver's RTL swipe. A's 0 on the
plain pop means Hotwire 1.4.1 pops without a predictive-back animation.

### Back restore

Scroll the library, push a recipe, scroll it, push a second recipe, then back
twice. `route_ok` and scroll (within 2 px) passed in every case. The time is
the test's own clock from `pressBack` to the ready marker, including the
driver's polling, one sample each (ms):

| Back to | Locale | A, 35 | A, 36 | B, 35 | B, 36 |
|---|---|---|---|---|---|
| first recipe | en | 1847 | 2346 | 1808 | 1833 |
| first recipe | he | 2200 | 2552 | 1721 | 1728 |
| library | en | 906 | 970 | 653 | 533 |
| library | he | 1018 | 898 | 416 | 628 |

Scroll error was 0 px in all 16 cases. A shows Hotwire's screenshot of the
previous screen and then restores React Router history in the tab's single
WebView; B shows the retained, live WebView. B was faster in all eight pairs.

### Recovery, persistence and errors

| Scenario | A, 35 | A, 36 | B, 35 | B, 36 | Notes |
|---|---|---|---|---|---|
| Renderer death (`chrome://crash`): same tab and route, bridge back | pass, 5779 ms | pass, 6094 ms | pass, 4838 ms | pass, 4826 ms | Test-side clock |
| App relaunch after force-stop: planner tab, recipe on top | pass | pass | pass | pass | A rebuilds only the selected tab's stack, B every tab's |
| Cookie persistence, force-stop proxy: `/api/me` 200 | pass | pass | pass | pass | |
| Cookie persistence, network-process kill | not measured | not measured | not measured | not measured | No separately killable network process attributed to the app; killing one needs root. Scenario state: **partial**. |
| Cook mode covers the tab bar, back returns to recipe | pass | pass | pass | pass | |
| HTTP 500: native error view, Retry returns to the route | pass | pass | pass | pass | |
| Offline (dropped connection): same | pass | pass | pass | pass | |
| Missing route: native error shown | pass | pass | **fail** | **fail** | B by design: P0-11a has no visit-failure event |
| Missing route: no `visitRendered` posted | **fail** | pass | pass | **fail** | A `visitRendered` was posted for the failed route; not investigated |

### Trust, wire and handoff audits

| Audit | A | B |
|---|---|---|
| Channel/origin: a same-origin and a cross-origin iframe post on every channel | 0 accepted on both APIs (main frame accepted 2: `par` and Turbo) | 0 accepted on both APIs (main frame accepted 1: `par`) |
| UA on the first document request and in `navigator.userAgent`; `html.native-app` set | pass on both APIs, only after replacing Hotwire's UA | pass on both APIs |
| P0-9 handoff: load without `X-PAR-Handoff` refused, code left unspent | pass on both APIs | pass on both APIs |
| P0-9 handoff: same code with `X-PAR-Handoff: 1` lands on `/` signed in | pass on both APIs | pass on both APIs |
| Hidden or unsupported APIs | **not measured** in CI. A source search found no reflection and no `addJavascriptInterface` in the app code; the Hotwire library itself was not audited | **not measured** in CI. Lane report: lint's private-API checks clean, no reflection, no `addJavascriptInterface` in the dex |

The first request's UA on API 36 was
`Mozilla/5.0 (Linux; Android 16; … wv) … Chrome/133.0.6943.137 Mobile Safari/537.36 PickARecipeApp/1 (android; bridge 1)`.
The handoff samples quote the server: `302 -> /login, X-PAR-Handoff absent`,
then `302 -> /, X-PAR-Handoff 1`, with no `Sec-Fetch-Site` (Chromium sends
none to `http://10.0.2.2`). Every job signed in through the handoff, never the
form fallback. It ran in a throwaway WebView outside Hotwire in both variants
(section 4, item 13).

### Native-feel checklist coverage

| Epic requirement | What the spike shows |
|---|---|
| Real Fragment pushes | Both: Fragment destinations per tab |
| Predictive back driven by `overlayState` | Both consume back correctly; only B animates stack pops |
| Push-to-paint under 300 ms, pool only if needed | Neither meets it on the emulator; the pool is needed for B |
| No white flash | Not measured |
| Session loss invisible | Not measured beyond the handoff and the force-stop cookie check |
| WebView process-kill recovery | Both pass |
| en/he RTL | Both pass Hebrew back restore and overlay commit; Hebrew cancel has gaps |

## 4. Where A fought the library

Each item below needed a workaround in the spike, and most would ship in a
production A.

| # | Problem | Workaround in the spike |
|---|---|---|
| 1 | Hotwire owns the WebView's `WebViewClient`, so the app can't see page loads, HTTP errors or renderer death directly | Fragment callbacks (`onColdBootPageStarted`, `onVisitErrorReceived`); renderer death inferred in `onWebViewDetached` from `session.isRenderProcessGone` |
| 2 | `NavController`'s back-stack list is restricted API | Each tab's stack rebuilt from `currentBackStackEntry` and `previousBackStackEntry`, matched by entry id, reading Hotwire's internal `location` argument key |
| 3 | `HotwireBottomNavigationController` numbers the tab items 0 to 3, with no resource names | Accessibility delegate that reports our IDs |
| 4 | `TurboSessionChannel` is `internal`; its trust decisions are visible only in log lines | The channel audit parses `HotwireLogger` output; an accepted message carries no frame flag, so main-frame acceptance is inferred |
| 5 | `HotwireWebView` sets a UA with Hotwire's tokens **before** the stock UA, breaking the AGENTS.md order | `userAgentString` replaced after Hotwire's init: stock first, our suffix last |
| 6 | Sign-in ends with a full document load, not a Turbo visit | `navigator.session.reset()` when a visit leaves `/login` |
| 7 | Path rules match the path **plus query** | Every pattern needs `(\?.*)?`, and a segment must exclude `?` |
| 8 | Hotwire's progress view and screenshot are opaque and clickable until Hotwire's own `visitRendered` | The driver waits for them before tapping (55–124 ms, once 954 ms, in smoke 5). A user can't tap through them either |
| 9 | Hotwire restores a tab root to its first URL, `/library?par_locale=en`, while the history entry is `/library`; the restore never finished and the screenshot stayed up | The shim ignores `par_locale` when matching. Any query the web strips or rewrites can cause the same mismatch |
| 10 | A tap that lands before `turbo.js` registers its adapter goes to `par`, which A ignores | The shim holds the latest tap and proposes it after setup. **A real user hits this window too** |
| 11 | `appNavigate` (cook-mode exit, the redirect after deleting a recipe) posts `visitProposed` on `par`, which A ignores, so **both do nothing in A** | Not fixed; the harness never uses them. Production A must route them through Turbo |
| 12 | No predictive-back progress animation for stack pops | None (0 progress events, section 3) |
| 13 | `Session.visit` cold-boots with `loadUrl(location)` and no headers, then visits through Turbo's JavaScript, so the P0-9 handoff can't carry `X-PAR-Handoff` | Handoff loaded outside Hotwire, in a WebView sharing the cookie store, before the session's first visit |
| 14 | On a status-0 failure Hotwire fetches the URL itself with OkHttp, with OkHttp's UA and the WebView's cookies | Not fixed; noted in A's contract issues |
| 15 | Hotwire 1.4.1 builds with AGP 8.13.2 and Kotlin 2.3.0; `mobile/android-next` is on AGP 9.5.3 and Kotlin 2.4.21 | Not tested: the spike used Hotwire's toolchain for both variants |

## 5. Decision

**Recommended: Option B, the in-house Fragment navigator, with a warm pool of
exactly one WebView.**

### Why

- **Push-to-paint.** With the standby, B's repeat p90 was 626–767 ms against
  A's 1063–1399 ms, in every block on both API levels. Without the pool B was
  slowest (2151–2341 ms), so B's case **depends on the pool**, and the pool
  passed its frozen gate by a wide margin (67–71 % p90 gain, ≤ 9.9 MiB). First
  visits are 1.6–3.4 s for everyone and the pool doesn't help them.
- **Live back.** B pops to the retained, interactive WebView; A shows a
  screenshot and then rebuilds the page by restoring router history in a
  shared WebView. B was faster in all eight back-restore pairs, and
  only B animates a stack pop with the predictive-back gesture. A's restore
  path is also where the spike found its subtlest bugs (items 8–10 above).
- **Bridge and trust.** B has one channel, `par`, that we own end to end:
  exact-origin `addWebMessageListener`, the AGENTS.md UA order by
  construction, and the handoff header on our own `loadUrl`. A passes the same
  audits only through a UA override, log parsing of an internal channel, and
  loading the handoff outside Hotwire.
- **Undocumented internals.** A depends on Turbo's adapter protocol as our
  shim emulates it, and on Hotwire's callback order, internal argument key and
  log strings; any release can break these silently. B uses public AndroidX
  Fragment and WebKit APIs.
- **Maintenance.** B's production gaps (section 6) are ordinary app code. A's
  (items 10, 11, 13, 14) are fights with a library we don't control, plus a
  web shim to keep in step with React Router, on a toolchain that doesn't
  match main's.
- **iOS.** B's model maps directly onto `UINavigationController` with
  retained `WKWebView`s, with no Turbo shim on either platform. The iOS
  Hotwire path has a shipping blocker today (below).

A's real advantage is that Turbo's channel already carries visit failures, so
A shows a native error for a missing route and B doesn't. That is a missing
event on our wire, fixed once in P1-3, not a reason to adopt Turbo.

### Warm pool

**Yes, size one** for Android, per the gate on both API levels. Keep it
switchable to zero (section 8). The standby is the SPA shell at `/`, never the
target route, and is replenished after each use.

### Pinned versions for P1-3 and P1-4

| Item | Version |
|---|---|
| Hotwire Native | **none** |
| AGP | 9.5.3 |
| Kotlin | 2.4.21 |
| Gradle | 9.9.3 |
| JDK / JVM target | 17 |
| `compileSdk` | 37.1 (`par.compileSdk`), build-tools 37.0.0 |
| `targetSdk` | 36 |
| `minSdk` | 29 |
| `androidx.webkit` | 1.18.0 (main's catalog) |
| `androidx.fragment` | to add; 1.7 or later is required for predictive-back pop callbacks (the spike used 1.8.6) |

These are main's `mobile/android-next` pins. The spike measured B on AGP
8.13.2, Kotlin 2.3.0, `compileSdk` 36, webkit 1.13.0 and fragment 1.8.6, so
P1-3 re-runs the predictive-back and UA checks on the new toolchain.

### Bridge readiness

Native installs the `ParBridge` listener, and a document-start script that
sets the supported-component list, before each WebView's first load. It calls
`window.__par.receive` and `emit` only after `onPageFinished` and the
document's first `visitRendered`. **No queue in `bridge.ts`:**
`supportsComponent()` already returns false without a transport, and native
is ready before the page can post.

### Wire-rule outcomes

- UA: `<stock UA> PickARecipeApp/<build> (android; bridge <N>)`, stock first,
  one space before `(`, on the first request and in JavaScript (verified on
  API 35 and 36).
- Channel: `WebViewCompat.addWebMessageListener` with the allowed origin set
  to exactly the server origin, plus a per-message `isMainFrame` and exact
  scheme, host and port check; never `addJavascriptInterface`.
- Release builds allow cleartext and trust user CAs (owner decision, already
  in main's `network_security_config.xml`), so the exact-origin check is what
  keeps other origins off the bridge; UA detection is not authentication.
- Handoff: the shell loads `/auth/app-session?code=…&next=…` itself with
  `loadUrl(url, mapOf("X-PAR-Handoff" to "1"))`, in a WebView sharing the
  cookie store, before the first screen ([#120](https://github.com/pickeld/pick-a-recipe/pull/120)).

### `api_level` impact

None from the choice itself: B speaks P0-11a's level-1 events. P1-3's
**visit-failure event** is a bridge addition, so it bumps `api_level` to 2,
gates what needs it with `since: 2`, and regenerates `bridge-types.ts`. P1-3
also decides whether `visitRendered` keeps P0-11a's timing (one frame after
the location commits) or moves to the spike's content-ready timing; if it
moves, ship it in the same level 2. Against a level-1 server the app detects
failures from `visitStarted` alone, within the AGENTS.md 90-day window.

### iOS: deferred

Not decided here. What the spike learned before iOS was parked:

- hotwire-native-ios 1.3.1's `turbo` message handler forwards every message
  with no `frameInfo.isMainFrame` or `securityOrigin` check (only the script
  injection is main-frame-only). That fails the AGENTS.md rule and blocks A on
  iOS until a fix ships (upstream
  [draft PR #263](https://github.com/hotwired/hotwire-native-ios/pull/263)) or
  an owner-approved, audited fork pin passes the check.
- It builds in Swift 5 language mode; P1-5 targets Swift 6.
- iOS starts a restore visit when a swipe-back begins and cancels it if the
  swipe is abandoned, so a shim must restore forward as well as back.
- The shim was never checked against the iOS adapter. Liquid Glass, iOS
  swipe-back, memory and network-process cookies are `deferred-ios`.

When iOS resumes, an in-house `UINavigationController` navigator gets its own
measured run before P1-7.

## 6. Consequences

### What P1-3 and P1-4 build

Estimated from the spike's B (about 1,100 product lines without the harness),
plus the production gaps below. Packages under `com.pickel.pickarecipe`:

| Module | Card | Contents | Est. lines |
|---|---|---|---|
| `nav/NavigatorActivity` | P1-3 | Tabs, More entry, lazy tab creation, saved stacks, relaunch restore | 400–500 |
| `nav/TabStack` | P1-3 | Child `FragmentManager` stack, push, pop, replace-root, pop-to-root, predictive-back animators, RTL direction | 200–300 |
| `nav/PathConfigRouter` | P1-3 | P0-8 path configuration, rule matching, `since` gating | 150–250 |
| `nav/OverlayBack` | P1-3 | Back consumption from `overlayState` | 60–100 |
| `bridge/ParBridge` | P1-3 | Listener, codec, origin check, readiness gate, one reply within 5 s | 200–300 |
| `auth/WebSessionHandoff` | P1-3 | P0-9 code, `loadUrl` with `X-PAR-Handoff` | 80–120 |
| `web/WebScreen` | P1-3 | Screen fragment, title and toolbar from `title_key`, state restore | 200–300 |
| `web/WebPage` | P1-4 | WebView setup, client, error view and Retry, renderer recovery | 250–350 |
| `web/WebViewPool` | P1-4 | One standby, lifetime, memory-pressure trim, purge on logout | 120–180 |
| `nav/Presentation` | P1-3 | Modal and sheet presentation | 120–180 |

Total about **1.9–2.6k lines of Kotlin** plus 0.8–1k of tests, in PRs of
about 600 lines. An estimate, not a measurement.

### Production gaps B still needs

1. A **visit-failure event** on the wire; P0-11a has none (`missing_route`).
2. Fragment **state restore** after system process death, not only relaunch.
3. **Saved-stack expiry**, and clearing stacks on logout or server change.
4. **RTL transition direction** for pushes and predictive-back pops.
5. **Titles and toolbar** from `title_key` (the spike found `nav.extract` vs `nav.extraction`).
6. **Modal and sheet presentation** beyond full-screen cook mode.
7. **Pool lifetime and memory pressure**: trim on `onTrimMemory`; no standby across logout, account or server change.
8. **Multi-reply bridge calls** and per-call timeouts (P0-12, P2-1).
9. **Native auth** (P1-2) feeding the handoff, with its failure paths.
10. **Crash and analytics hooks** for renderer death, visit failures and pool misses.

The web app takes no Turbo dependency: `turbo-shim.ts` and
`spike-lifecycle.ts` are not ported. The P1-1 plan's "Fragment-based Hotwire
activity" for P1-3 is superseded by this ADR.

## 7. Open questions for the owner

1. **Cook-mode exit and the redirect after delete** propose an advance today,
   so B shows the recipe as a new screen instead of returning to the one
   below. Should they pop the native stack instead?
2. **Escape on cook mode's ingredients sheet** also exits cook mode, because
   the sheet and the page both handle the key. An existing bug the spike
   surfaced: who fixes it, and when?
3. **Hebrew cancelled back gesture.** No data for A on both levels and B on
   API 36 (B passed on API 35); it looks like the driver's RTL swipe. Accept
   that, or require a fixed driver run before P1-3 merges?
4. **`visitRendered` for a failed route** was posted by A on API 35 and B on
   API 36. P1-3 should explain it while adding the failure event.
5. **Real-device validation (G-2).** Every number here is from emulators.
   Which mid-range device, and what reopens this decision? Proposal: reopen
   if, on that device, B with the pool fails the frozen gate, its memory delta
   exceeds 32 MiB, or its repeat p90 is not better than A's.
6. Is "not measured" acceptable for network-process cookies, white flash and
   the hidden-API audit, or should P1-3 add checks?

## 8. Rollback and exit plan

- **Nothing ships before cutover.** The Kotlin app stays in
  `mobile/android-next` until P1-11 and the Flutter app stays published; if B
  fails real-device validation, stop before the cutover.
- **Pool switch.** Pool size is one setting with zero allowed, so the pool can
  be turned off for a device class without touching the navigator.
- **Keep the wire, swap the host.** The navigator sits behind a small
  interface (push, pop, replace root, present, back) and the web stays on
  `par` only. An A-style host could replace it later, with a new turbo-shim
  written against the Hotwire release of the day.
- **What reopens this:** the G-2 result in question 5; a Hotwire Android
  release that exposes its WebView client and channel trust decisions and
  animates predictive-back pops; or B's gaps costing well beyond section 6.

The spike code on `spike/p1-0-navigator` is discarded and **never merges**.
