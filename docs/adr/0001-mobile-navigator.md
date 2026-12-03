# ADR 0001: Mobile navigator

## 1. Status

**Accepted** by the owner on 2026-12-03: Option B with a pool of one, confirmed
only after P1-4 measures pool misses with the pool on and real-device
validation (G-2) passes. The owner also accepted the targets in question 5
and the cap of 8 retained WebViews plus the standby, and answered questions
1 and 2 (section 7).

- Date: 2026-12-03
- Deciders: pickeld (owner). Evidence prepared by the P1-0 spike (card P1-0).
- Scope: **Android only.** iOS is deferred by owner decision of 2026-12-02;
  it will be a future addendum to this ADR (section 5).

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
`791a9ec`; plan in `docs/plans/p1-0-navigator-spike.md`) built a thin
prototype of each: four lazy tabs, recipe pushes, full-screen cook mode,
overlay-aware predictive back, a native error view, renderer-death recovery
and relaunch restore. One shared harness (a spike build of the SPA, a Flask
server with seeded data and fault injection, a UiAutomator driver, a
summarizer) drove both on CI emulators at API 35 and 36 (`google_apis`,
x86_64, gesture navigation). Main Kotlin without tests or harness: A ≈1,115
lines (without `SpikeLaunch.kt` and `SpikeLogger.kt`), B ≈1,105 (without
`Harness.kt`); A also needed `turbo-shim.ts` (263 lines plus 395 of tests).

## 3. Evidence

All numbers are from **Android emulators on CI runners**, not devices. The
full run has 15 repeat push samples per block in two blocks, one first-visit
sample per block, and **one sample per case** for everything else: treat
single samples as pass/fail evidence, not timings to compare closely. p50 and
p90 are the median and the 90th percentile of a block's samples. PSS
(proportional set size) is a process's memory, with shared pages split among
the processes sharing them. Devices: `sdk_gphone64_x86_64`, WebView
124.0.6367.219 (API 35) and 133.0.6943.137 (API 36), built with AGP 8.13.2,
Kotlin 2.3.0 and `compileSdk` 36. Every job uploaded screen recordings
(`par-android-<variant>-<n>.mp4`); the owner's video review, day 5 of the
plan, is still to come.

### Runs

| Run | Profile, commit | Role |
|---|---|---|
| [47027695775](https://github.com/pickeld/pick-a-recipe/actions/runs/47027695775) | full, `791a9ec` | **Decision evidence**: API 35 from attempt 1, API 36 from attempt 2, a rerun of that job on the same SHA |
| same, attempt 1, API 36 | full, `791a9ec` | The emulator killed A during sign-in ("ANR … failed to complete startup", CPU pressure 91 %), so A has no data. B's data is valid and **failed the pool gate** |
| [47024006072](https://github.com/pickeld/pick-a-recipe/actions/runs/47024006072) | smoke 5, `ffcb536` | First run where the P0-9 handoff passed on every job. API 35's pool gate said **no pool** |
| [47019487357](https://github.com/pickeld/pick-a-recipe/actions/runs/47019487357) | smoke 4, `a277225` | Found Hotwire's views covering taps and the `par_locale` restore mismatch |
| [46984645881](https://github.com/pickeld/pick-a-recipe/actions/runs/46984645881) | smoke 3, `7543c37` | First run with working sign-in (form fallback); API 35 rerun once for a corrupt system image |
| [46931266242](https://github.com/pickeld/pick-a-recipe/actions/runs/46931266242) | smoke 1, `b11012c` | Harness bring-up; 2 methods passed per job |

Smoke runs use one block of 3 samples and are not decision evidence. The API
36 rerun is used because A needed paired data from the same emulator boot as
B; attempt 1's B result is reported below, not discarded. In the full run A
passed 16/17 methods and B 19/20 (more pool-state runs) on both levels; each
failed only the Hebrew `predictiveBack`.

### Push-to-paint

From the `ACTION_UP` on a recipe link to the later of the native transition
ending and the web's `visitRendered`, posted once the route's content has
painted. English; **block 1 / block 2**, in ms. B "standby" keeps one
unattached WebView with the SPA loaded; A has no pool (n/a, not zero benefit).

| API | Variant | First visit | Repeat p50 | Repeat p90 |
|---|---|---|---|---|
| 35 | A | 1994 / 1926 | 1111 / 833 | 1285 / 1063 |
| 35 | B, pool off | 1895 / 1715 | 1824 / 1628 | 2151 / 2200 |
| 35 | B, standby | 2600 / 1911 | 529 / 583 | 626 / 736 |
| 36 | A | 1605 / 3395 | 1199 / 975 | 1399 / 1127 |
| 36 | B, pool off | 2971 / 2286 | 1690 / 2106 | 2341 / 2227 |
| 36 | B, standby | 1993 / 1817 | 581 / 551 | 766 / 707 |

No sample failed. Per B's logcat, on each level 30 standby pushes used the
loaded standby (its own router switches to the recipe) and 2 were full loads:
the first visits, since each method starts a fresh process and the first tap
came before the standby had loaded. On API 35 those were slower than with the
pool off, possibly from startup contention. **First visits are untested with
a ready standby.**

**The 300 ms target.** No variant meets it. In all 60 pushes that used the
standby, the native transition ended first (median 369 ms, with a 250 ms
animator) and content was ready at a median of 565 ms. The floor is the
route's render plus the recipe fetch, which no navigator changes, so the
target can't stand as written; question 5 proposes a replacement.

### Pool gate

Frozen before sampling: size one only if the standby improves repeat p90 by
both ≥ 75 ms and ≥ 20 % in every block, the four-tab memory delta is ≤ 32 MiB
(app PSS plus WebView renderer PSS), and nothing regresses.

| Run | API | Block | p90 off (ms) | p90 standby (ms) | Gain | Result |
|---|---|---|---|---|---|---|
| Decision | 35 | 1 / 2 | 2151 / 2200 | 626 / 736 | 71 % / 67 % | holds |
| Decision | 36 | 1 / 2 | 2341 / 2227 | 766 / 707 | 67 % / 68 % | holds |
| Attempt 1 | 36 | 1 / 2 | 2580 / 2453 | 1284 / 2168 | 50 % / **11.6 %** | **fails** |
| Smoke 5 | 35 | 1 | 2449 | 2048 | **16 %** | **fails** |

Attempt 1's block 2 gained only 285 ms; its summary read "undecided: API
levels disagree". The cause is **pool misses**: 4 of its 30 standby pushes (1
in block 1, 3 in block 2) came while the replacement standby was still
loading and fell back to a full load (1452–2221 ms), on a boot whose CPU
pressure reached 91 % at A's ANR. Smoke 5's API 35 failure has the same cause
(2 of 3 repeat pushes missed). Across smoke runs 3 to 5 and both full
attempts, **2 of 10 per-level verdicts say no pool**, both with misses, and
no run measured the miss rate at a user's pace (the harness pushes every 3 s).

**Correctness with the pool on was not tested.** `run-android.sh` passes
`par_pool` only to `pushToPaint` and `tabsMemory`; back restore, predictive
back, renderer death (including the standby's own), relaunch, errors, cook
mode and the missing route all ran with the pool off.

Four-tab memory after visiting every tab, decision run (one sample each, MiB):

| API | Variant | App PSS | Renderer PSS | Total | Δ vs off | WebViews | Processes |
|---|---|---|---|---|---|---|---|
| 35 | A | 134.1 | 84.8 | 218.9 | | 4 | 3 |
| 35 | B, off | 121.3 | 90.3 | 211.7 | | 4 | 3 |
| 35 | B, standby | 124.2 | 97.4 | 221.6 | +9.9 | 5 | 3 |
| 36 | A | 155.9 | 122.7 | 278.6 | | 4 | 2 |
| 36 | B, off | 147.5 | 122.5 | 270.0 | | 4 | 2 |
| 36 | B, standby | 146.9 | 123.5 | 270.5 | +0.5 | 5 | 2 |

The standby's delta, API 35 / 36: smoke 3 −0.9 / +13.7, smoke 4 +1.5 / +13.2,
smoke 5 +18.0 / +11.7, full attempt 1 +9.9 / +13.5, attempt 2 +9.9 / +0.5:
single samples from −0.9 to +18.0 MiB, all under 32 MiB, never with deep stacks.

### Predictive back and the web overlay

In brackets, the back-progress callbacks seen. Only a committed gesture with
the overlay open may send `app/back`.

| Case | Locale | A, API 35 | A, API 36 | B, API 35 | B, API 36 |
|---|---|---|---|---|---|
| Overlay open, commit: closes overlay, stays on screen | en | pass (47) | pass (39) | pass (30) | pass (29) |
| | he | pass (37) | pass (29) | pass (33) | pass (29) |
| Overlay open, cancel: stays open, no `back` sent | en | pass (77) | pass (72) | pass (54) | pass (61) |
| | he | **no data** | **no data** | pass (54), then the method failed | **no data** |
| Second gesture after the overlay closed pops | en | pass (42) | pass (34) | pass (68) | pass (64) |
| No overlay: gesture pops the stack | en | pass (not counted) | pass (not counted) | pass (36) | pass (33) |

**No job has Hebrew data for the last two cases**: in all four Hebrew runs the
method threw `par.overlay.close not found` right after the cancel case. On API
35 B's cancel reached `OverlayBack` (logcat), so "the driver's RTL swipe"
explains at most the three "no data" cells. On API 36 the on-screen keyboard
logged activity during the gesture. The API 35 recordings of both apps show
the web's sous-chef chat panel after the cancel swipe, with the keyboard (B)
or a text selection (A), and no close button in view; the cause is unknown.

A's counters live only in `OverlayBack`, enabled only while the overlay is
open, so they never see Hotwire's own pop. In the recordings (frame by frame
on API 35, one frame per second on API 36) A's screen stays still during the
gesture, with only the system back arrow, then cuts to the library; B's
screen slides and fades with the finger. One gesture per level.

### Back restore

Scroll the library, push a recipe, scroll it, push a second recipe, then back
twice. `route_ok` and scroll (within 2 px) passed in every case. The time is
the test's clock from `pressBack` to the ready marker, including the driver's
100 ms polling, one sample each (ms):

| Back to | Locale | A, 35 | A, 36 | B, 35 | B, 36 |
|---|---|---|---|---|---|
| first recipe | en | 1847 | 2346 | 1808 | 1833 |
| first recipe | he | 2200 | 2552 | 1721 | 1728 |
| library | en | 906 | 970 | 653 | 533 |
| library | he | 1018 | 898 | 416 | 628 |

Scroll error was 0 px in all 16 cases, but **library scroll restore was never
exercised**: the saved library scroll was 0 in all 8 library cases; only the
8 recipe cases had moved (853–1897 px). B was faster in seven pairs by more
than the poll interval; the eighth (English, first recipe, API 35) is 39 ms
apart.

### Recovery, persistence and errors

All ran with the pool off.

| Scenario | A, 35 | A, 36 | B, 35 | B, 36 | Notes |
|---|---|---|---|---|---|
| Renderer death (`chrome://crash`): same tab and route, bridge back | pass, 5779 ms | pass, 6094 ms | pass, 4838 ms | pass, 4826 ms | Test-side clock |
| App relaunch after force-stop: planner tab, recipe on top | pass | pass | pass | pass | A rebuilds only the selected tab's stack, B every tab's |
| Cookie persistence, force-stop proxy: `/api/me` 200 | pass | pass | pass | pass | |
| Cookie persistence, network-process kill | not measured | not measured | not measured | not measured | No separately killable network process attributed to the app; killing one needs root. Scenario state: **partial**. |
| Cook mode covers the tab bar, back returns to recipe | pass | pass | pass | pass | |
| HTTP 500 and offline: native error view, Retry returns to the route | pass | pass | pass | pass | |
| Missing route: native error shown | pass | pass | **fail** | **fail** | B by design: P0-11a has no visit-failure event |
| Missing route: no `visitRendered` posted | **fail** | pass | pass | **fail** | Flaky in both since smoke 3 (B in 6 of 9 job runs, A in 2 of 7): likely the shared spike lifecycle |

### Trust, wire and handoff audits

| Audit | A | B |
|---|---|---|
| Channel/origin: a same-origin and a cross-origin iframe post on every channel | 0 accepted on both APIs (main frame accepted 2: `par` and Turbo) | 0 accepted on both APIs (main frame accepted 1: `par`) |
| UA on the first document request and in `navigator.userAgent`; `html.native-app` set | pass on both APIs, only after replacing Hotwire's UA | pass on both APIs |
| P0-9 handoff: refused without `X-PAR-Handoff`, code left unspent; the same code with the header lands on `/` signed in | pass on both APIs | pass on both APIs |
| Hidden or unsupported APIs | **not measured** in CI. A source search found no reflection and no `addJavascriptInterface` in the app code; the Hotwire library itself was not audited | **not measured** in CI. Lane report: lint's private-API checks clean, no reflection, no `addJavascriptInterface` in the dex |

The first request's UA on API 36 ended `… Mobile Safari/537.36
PickARecipeApp/1 (android; bridge 1)`. Every job signed in through the
handoff, in a throwaway WebView outside Hotwire, with no `Sec-Fetch-Site`
(Chromium sends none to `http://10.0.2.2`).

## 4. Where A fought the library

Each item needed a workaround in the spike; most would ship in a production A.

| # | Problem | Workaround in the spike |
|---|---|---|
| 1 | Hotwire owns the WebView's `WebViewClient`, so the app can't see page loads, HTTP errors or renderer death directly | Fragment callbacks (`onColdBootPageStarted`, `onVisitErrorReceived`); renderer death inferred in `onWebViewDetached` from `session.isRenderProcessGone` |
| 2 | `NavController`'s back-stack list is restricted API | Each tab's stack rebuilt from `currentBackStackEntry` and `previousBackStackEntry`, matched by entry id, reading Hotwire's internal `location` argument key |
| 3 | `HotwireBottomNavigationController` numbers the tab items 0 to 3, with no resource names | Accessibility delegate that reports our IDs |
| 4 | `TurboSessionChannel` is `internal`; its trust decisions are visible only in log lines | The channel audit parses `HotwireLogger` output; an accepted message carries no frame flag, so main-frame acceptance is inferred |
| 5 | `HotwireWebView` sets a UA with Hotwire's tokens **before** the stock UA, breaking the AGENTS.md order | `userAgentString` replaced after Hotwire's init: stock first, our suffix last |
| 6 | Sign-in ends with a full document load, not a Turbo visit | `navigator.session.reset()` when a visit leaves `/login` |
| 7 | Path rules match the path **plus query** | Every pattern needs `(\?.*)?`, and a segment must exclude `?` |
| 8 | Hotwire's progress view and screenshot are opaque and clickable until Hotwire's own `visitRendered`; a user can't tap through them either | The driver waits while a native view covers the target. Waits over its 50 ms poll: smoke 5, A 56–388 ms on API 35 and 61–954 ms on API 36 (10 taps each); full run, A 53–321 ms over 57 taps and B 51–143 ms over 34, so part of each wait is the push transition |
| 9 | Hotwire restores a tab root to its first URL, `/library?par_locale=en`, while the history entry is `/library`; the restore never finished and the screenshot stayed up | The shim ignores `par_locale` when matching. Any query the web strips or rewrites can cause the same mismatch |
| 10 | A tap that lands before `turbo.js` registers its adapter goes to `par`, which A ignores | The shim holds the latest tap and proposes it after setup. **A real user hits this window too** |
| 11 | `appNavigate` (cook-mode exit, the redirect after deleting a recipe) posts `visitProposed` on `par`, which A ignores, so **both do nothing in A** | Not fixed; the harness never uses them. Production A must route them through Turbo |
| 12 | Stack pops don't follow the predictive-back gesture: in the recordings A's screen stays still until the commit | None |
| 13 | `Session.visit` cold-boots with `loadUrl(location)` and no headers, then visits through Turbo's JavaScript, so the P0-9 handoff can't carry `X-PAR-Handoff` | Handoff loaded outside Hotwire, in a WebView sharing the cookie store, before the session's first visit |
| 14 | On a status-0 failure Hotwire fetches the URL itself with OkHttp, with OkHttp's UA and the WebView's cookies | Not fixed; noted in A's contract issues |
| 15 | Hotwire 1.4.1 builds with AGP 8.13.2 and Kotlin 2.3.0; `mobile/android-next` is on AGP 9.5.3 and Kotlin 2.4.21 | Not tested: the spike used Hotwire's toolchain for both variants |

## 5. Decision

**Recommended: Option B, the in-house Fragment navigator, with a pool of one,
confirmed only after P1-4 measures pool misses with the pool on and
real-device validation (G-2) passes.**

### Why

- **Push-to-paint.** With the standby, B's repeat p90 in the decision run was
  626–766 ms against A's 1063–1399 ms in every block; without it B was
  slowest (2151–2341 ms). So B's case **depends on the pool**, and the pool on
  its miss rate: 2 of 10 per-level verdicts failed the gate, both from misses.
  First visits are 1.6–3.4 s for everyone.
- **Live back.** B pops to the retained, live WebView; A shows a screenshot
  and rebuilds the page from router history. B was faster in seven of eight
  back-restore pairs, only B's screen follows the predictive-back gesture in
  the recordings, and A's restore path held its subtlest bugs (items 8–10).
- **Bridge and trust.** B has one channel, `par`, owned end to end. A passes
  the same audits only through a UA override, log parsing of an internal
  channel, and loading the handoff outside Hotwire.
- **Internals and maintenance.** A depends on our shim's emulation of
  Turbo's adapter and on Hotwire's callback order, internal argument key and
  log strings, which any release can break silently, on a toolchain that
  doesn't match main's. B uses public AndroidX APIs, and its gaps (section 6)
  are ordinary app code.
- **iOS (unmeasured).** B's model should map onto `UINavigationController`
  with retained `WKWebView`s and no Turbo shim; nothing on iOS was run.

A's real advantage is that Turbo's channel already carries visit failures, so
A shows a native error for a missing route and B doesn't. That is a missing
event on our wire, fixed once in P1-3, not a reason to adopt Turbo.

### Warm pool

**Size one**, switchable to zero (section 8), on these terms:

- P1-4 creates the standby only after the first screen's `visitRendered` and
  refills it after each use; a push that finds it still loading is a pool
  miss and loads normally.
- It is never the target route. At `/`, each refill boots the full home
  route with its queries and its own Socket.IO connection. Proposal: a
  minimal shell route that starts neither (a web change with a `parity.yaml`
  rule), or deferring both until the first `navigate`.
- **Retained-WebView cap: 8 screens plus the standby** (four tab roots and
  four deeper screens), replacing the P1-4 card's 4-WebView cap, which
  leaves no room beyond the tab roots. Past the cap, or on `onTrimMemory`,
  the least recently shown screen that is neither a tab root nor on screen
  loses its WebView; it keeps its URL and scroll, and reloads and restores
  both when shown. P1-4 checks memory with deep stacks and adjusts the cap.

### Pinned versions for P1-3 and P1-4

| Item | Version |
|---|---|
| Hotwire Native | **none** |
| AGP / Kotlin / Gradle / JDK | 9.5.3 / 2.4.21 / 9.9.3 / 17 |
| `compileSdk` | 37.1 (`par.compileSdk`), build-tools 37.0.0 |
| `targetSdk` / `minSdk` | 36 / 29 |
| `androidx.webkit` / `androidx.activity` | 1.18.0 / 1.13.0 (main's catalog; spike 1.13.0 / 1.10.1) |
| `androidx.fragment` | to add; 1.7 or later for predictive-back pop callbacks (spike 1.8.6) |
| Material | 1.14.0 (main; spike 1.12.0). The spike also used AppCompat 1.7.0, which main doesn't have |

The spike measured on AGP 8.13.2, Kotlin 2.3.0 and `compileSdk` 36, and only
on API 35 and 36, while `minSdk` is 29 and back-progress events exist only
from API 34. On main's toolchain P1-3 re-runs the channel audit, the
predictive-back check and the UA check.

### Bridge readiness

Before each WebView's first load, native installs the `ParBridge` listener
and a document-start script that sets `data-bridge-components` on `<html>` to
the supported components. That needs `WebViewFeature.DOCUMENT_START_SCRIPT`:
without the attribute, `bridge.ts` treats every component as supported at
bridge ≥ 1, so without the feature the app shows its WebView-update screen
instead. **No queue in `bridge.ts`:** `supportsComponent()` already returns
false without a transport, and native is ready before the page can post.

### Wire-rule outcomes

- UA: the stock UA, a space, then `PickARecipeApp/<build> (android; bridge
  <N>)`, on the first request and in JavaScript (verified on API 35 and 36).
- Channel: `addWebMessageListener` with exactly the server origin, plus a
  per-message `isMainFrame` and exact origin check; never
  `addJavascriptInterface`. Release builds allow cleartext and user CAs
  (owner decision), so this check is what keeps other origins off the bridge.
- Timing: unsolicited emits wait for `onPageFinished` and the first
  `visitRendered`. A reply goes out as soon as its request arrives, within
  5 s and before any picker or permission prompt (the spike's `reply()`
  waited for the emit gate; P1-3 must not).
- Visibility: every WebView not on screen (other tabs, screens below the top,
  the standby) must report `visibilityState` hidden and fire
  `visibilitychange`; P1-3 tests each case. This drives `socket.ts`'s 60 s
  idle disconnect and React Query's refetch when a retained screen returns.
- `appResumed` goes to every loaded WebView, retained screens and the standby
  alike. Each reconnects Socket.IO and invalidates `RESUME_QUERY_PREFIXES`;
  the cap bounds that, and the shell route makes the standby's share free.
- `toast.show` is shown once per `key` across all WebViews; a
  `kind: "error"` toast stays until dismissed.
- **Wire-rule exceptions: none.**

### Session handoff

- The shell loads `/auth/app-session?code=…&next=…` itself with
  `loadUrl(url, mapOf("X-PAR-Handoff" to "1"))` on the server's final origin
  (redirects drop the header), in a throwaway WebView before the first screen
  ([#120](https://github.com/pickeld/pick-a-recipe/pull/120)). Optional:
  doing it in the first screen or the standby saves one SPA boot.
- `X-PAR-Handoff` goes only on a URL the app built from a code it minted
  itself: never in navigation interception, a reload or a generic helper.
- A main-frame load of `/login`, or `auth.expired`, triggers a silent
  re-handoff, at most once per 30 s, before native sign-in; then every
  retained screen and the standby that landed on `/login` reloads. A load of
  `/logout` is native sign-out.

### WebView storage isolation: per-account profiles (2026-12-03)

- **Decision.** Every app WebView (tab screens, the standby, sheets, pages
  rebuilt after a renderer death) is bound with `WebViewCompat.setProfile`
  before first use to its session's profile (androidx.webkit 1.18
  `MULTI_PROFILE`), never the default one. Cookies, Web Storage, IndexedDB,
  Cache Storage and the HTTP cache all live in the profile, and the app reads
  cookies only through the profile's own `CookieManager`.
- **Incarnations.** A profile name is `p_` plus 32 random hex digits, fixed
  in the session record at install. A small persisted ledger maps each
  account (32 hex digits of SHA-256(server origin, newline, `account_id`), so
  it holds no id) to its current profile. A sign-in after an expiry gets the
  account's current profile back; a retirement (the sign-out tap, `/logout`,
  a revoked device, a server switch, another account's shell) drops the
  mapping at once, in memory, so the account's next sign-in, even in the same
  process, gets a profile never used before. A session without an
  `account_id` (a server before
  [#204](https://github.com/pickeld/pick-a-recipe/pull/204)) always gets a
  new one.
- **Deletion is housekeeping, not isolation.** Chromium keeps a profile
  loaded until the process ends, and `ProfileStore.deleteProfile` throws for
  any profile this process loaded (a WebView, `getOrCreateProfile` or
  `getProfile`), even after its WebViews are destroyed. A retired profile
  therefore stays in the ledger's delete set and is deleted at a later cold
  start, before anything loads it; it is never handed out again, so a delay
  only leaves data at rest. Deletion never blocks a load or a sign-in, and
  never touches the current, last-bound, stored session's or default
  profile.
- **Sign-out record.** Every sign-out notes the profile it retires on disk
  before the remote logout. The note stays until the stored session is
  cleared and the retirement is in the stored ledger; while it names the
  stored session's profile, the next process's load clears that session
  instead of restoring it, and retires the profile.
- **Expiry keeps the profile.** A refused refresh retires nothing: the
  server answers an expired and a revoked family with the same 401, so the
  app treats both as an expiry and keeps the profile for the account's next
  sign-in.
- **Why.** The deletion-ordered purge gate (wipe the shared store before the
  next account loads) took three review rounds of ordering bugs, each a way
  for one account's data to reach the next. `account_id` lets the same account
  on the same server map to the same profile, so a re-sign-in after an expiry
  keeps the P2-11 offline queue, which a wipe on every session change lost.
- **Fail closed.** A WebView without `MULTI_PROFILE` (WebView 110 and older on
  most devices) loads nothing: startup blocks with "Update Android System
  WebView", and MainActivity checks again before any WebView exists.
- **Handoff.** The first handoff of a session (server and generation) counts
  only once its page lands on content (`onPageFinished` on a non-login URL,
  or `visitRendered`). Until then other pages wait for that page, share one
  mint, and mint again if it fails, parks or lands on `/login`; a retry, and
  the automatic retry once back online, load the content path, never the
  one-time code URL. Each shell's gate is bound to the session generation it
  started with: a code minted after another sign-in is discarded, never
  carried into this profile.
- **No web login.** A main-frame `/login` in an app WebView never loads: it
  re-hands off, or within the 30 s window (or without a native session) it
  is cancelled and native sign-in shows. A web sign-in there would put
  another account into this account's profile.
- **Downloads.** A finished download is shown only to a shell of the profile
  that started it; one whose shell was replaced by another account's is
  dropped.
- **iOS mirror.** `WKWebsiteDataStore(forIdentifier:)` (iOS 17) with a random
  UUID per incarnation, mapped per account the same way, and
  `WKWebsiteDataStore.remove(forIdentifier:)` once no web view uses it.

### Modal routes: closing a sheet (2026-12-03)

**Status: accepted (coordinator, 2026-12-03).**

A `modal` rule (`contracts/parity.yaml`; today `/library/:recipeId/edit` and
`/library/:recipeId/plan`) opens as a sheet over the visible screen, on the
current tab, whatever its rule's `tab`. Its page closes it with
`visitProposed`, and `path` is always the modal's parent route (its path
without the last segment, `modalParent` in `@/lib/modal-route`):

- **From bridge level 2: `pop`.** The same exit as cook mode (question 1).
  The shell dismisses the sheet and its WebView never navigates; the screen
  it covered shows again, and refetches its queries when its
  `visibilitychange` fires. `path` is used only when no sheet is open and
  nothing is below the proposer, which happens only on a shell that showed
  the modal as a plain screen: then `path` replaces it, as for any `pop`.
- **Below level 2: `replace` with the parent.** From a sheet it means the
  same as `pop`: dismiss the sheet; if the parent is not the screen under
  it, navigate that screen in place to the parent. A shell must never load
  the parent inside the sheet's WebView, and must never replace the screen
  under a sheet with a route it did not ask for.
- **A sheet opened with nothing of its own below** (an app link, a push
  notification or a cold start on `/library/7/edit`) still covers whatever
  screen is visible. Closing it dismisses it onto that screen; it does not
  open `/library/7` first.
- **A shell without sheets** shows a modal route as a pushed screen. Closing
  with `pop` pops it back onto the screen that opened it. Closing with
  `replace` would instead show the parent in its place and leave two copies
  of the recipe on the stack, which is why level 2 uses `pop`.

**One server process.** A modal route that loads server-side state must
reach the process that holds it. Staged imports (`/import/<token>/options`,
PAR-062) live only in that process's memory, as the import commit already
does, and so do the job-intake keys and the sign-in throttle. The server runs
as a single process (`socketio.run` in `ui/app.py`, `async_mode='threading'`).
Running more than one worker needs those stores moved to the database or
sticky routing first.

The web picks the action from the UA's `bridge <N>` (`leaveModalRoute` in
`ui/frontend/src/lib/native/navigation.ts`). In the browser a modal route
is a dialog over the background location, or a page on a direct load, and
closes with `history.back()` or a replace; no shell sees either.

### `api_level` impact

When this ADR was written, level 1 was open (`SHIPPED_API_LEVEL = 0`) and
the visit-failure event could join level 1 without a bump. Levels 1 and 2
have shipped since (`SHIPPED_API_LEVEL = 2`, `api_level` 2), so the
visit-failure event now needs the next level: it lands with an `api_level`
bump of exactly +1, carries `since` at that level, and comes with a
regenerated `bridge-types.ts`. The same holds for moving `visitRendered` from
P0-11a's timing to the spike's content-ready timing, since that changes what
the event means.

`since` in `contracts/bridge-contract.json`, on a component or a root event
(the reserved `app` component), means level 1 when absent; when present it
is an integer from 1 to `api_level`. `validate_bridge_contract` and
`gen-bridge.mjs` both reject anything else, `null` included. Most root
events, such as `visitProposed` and `visitRendered`, have no `since` because
they are level 1; `language` and `localeChanged` carry `since: 2`.

### iOS: future addendum

Not decided here; nothing on iOS was measured. hotwire-native-ios 1.3.1's
`turbo` handler forwards every message with no `frameInfo.isMainFrame` or
`securityOrigin` check, failing the AGENTS.md rule until a fix ships
([draft PR #263](https://github.com/hotwired/hotwire-native-ios/pull/263)) or
an audited fork pin passes, and it builds in Swift 5 mode (P1-5 targets
Swift 6). An in-house `UINavigationController` navigator gets its own run
before P1-7.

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
| `auth/WebSessionHandoff` | P1-3 | P0-9 code, `loadUrl` with `X-PAR-Handoff`, re-handoff, `/logout`, reloads after a re-handoff | 150–250 |
| `web/WebScreen` | P1-3 | Screen fragment, title and toolbar from `title_key`, state restore | 200–300 |
| `web/WebPage` | P1-4 | WebView setup, client, error view and Retry, renderer recovery | 250–350 |
| `web/WebViewPool` | P1-4 | One standby, lifetime, retained-WebView cap, memory-pressure trim, closed on logout | 150–220 |
| `nav/Presentation` | P1-3 | Modal and sheet presentation | 120–180 |

Total about **1.9–2.8k lines of Kotlin** plus 0.8–1k of tests, in PRs of
about 600 lines. An estimate, not a measurement, covering **only the
navigator core**. Not in it: P1-3's path-config fetch with ETag cache and
bundled fallback, native More screen, external (Custom Tabs) and
`native_auth` presentations, its components (`page`, `button`, `badges`,
`toast`, `theme`) and the web side of the visit-failure event; P1-4's work
per WebView (file chooser, downloads, IME insets, pull-to-refresh, splash
hold); P2-11 offline (on a pool miss the SPA boots from cache); and P2-1/P2-2's
`clipboard`, `share`, `download`, `browser`, `wakeLock`, `haptic` and
`timers`.

### Production gaps B still needs

1. A **visit-failure event** on the wire; P0-11a has none (`missing_route`).
2. Fragment **state restore** after system process death, not only relaunch.
3. **Saved-stack expiry**, and clearing stacks on logout or server change.
4. **RTL transition direction** for pushes and predictive-back pops.
5. **Titles and toolbar** from `title_key` (the spike found `nav.extract` vs `nav.extraction`).
6. **Modal and sheet presentation** beyond full-screen cook mode.
7. **Pool misses, correctness and memory** (P1-4): measure the pool-miss
   rate (pushes that arrive before the standby is refilled) at a user's pace;
   run the whole suite with the pool on, including the standby's own renderer
   death; check memory with deep stacks; trim on `onTrimMemory`; no standby
   across logout, account or server change.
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
   **Owner, 2026-12-03: yes, pop.** Both go back a screen, so Back never
   lands on a stale page. A follow-up card carries the web change.
   The web sends `visitProposed` with action `pop` from bridge level 2:
   pop the top screen, or show `path` in its place when nothing is below.
   Below level 2 it keeps proposing an advance.
   Closing a modal route uses the same `pop` from level 2 (section 5,
   "Modal routes"), so cook mode, edit and plan share one exit. Proposed
   2026-12-03 in PAR-063. **Accepted (coordinator, 2026-12-03).**
2. **Escape on cook mode's ingredients sheet** also exits cook mode, because
   the sheet and the page both handle the key. An existing bug the spike
   surfaced. **Owner, 2026-12-03: fix it** so Escape closes only the sheet
   (same follow-up card).
3. **Hebrew predictive back.** The Hebrew cancel lacks data for A and for B
   on API 36, and the last two cases lack Hebrew data everywhere; every
   Hebrew run lost the close button after the cancel swipe (section 3).
   Require a fixed driver run, and your video review, before P1-3 merges?
4. **`visitRendered` for a failed route** is flaky in both variants. P1-3
   should explain it while adding the failure event.
5. **Real-device validation (G-2) and targets.** Which mid-range device?
   Proposal: replace the 300 ms push-to-paint target with a native
   transition that ends within 300 ms and a repeat push-to-paint p90 with the
   pool of at most 1,000 ms, or a tolerance you set. Reopen this decision if,
   on that device, B with the pool misses either, its memory delta exceeds
   32 MiB, or more than 10 % of pushes are pool misses (P1-4's measurement).
   **Owner, 2026-12-03: accepted as proposed.**
6. Is "not measured" acceptable for network-process cookies, white flash and
   the hidden-API audit, or should P1-3 add checks?

## 8. Rollback and exit plan

- **Nothing ships before cutover.** The Kotlin app stays in
  `mobile/android-next` until P1-11 and the Flutter app stays published; if B
  fails real-device validation, stop before the cutover.
- **Pool switch.** Pool size is a server-delivered setting (for example in
  the path configuration's `settings`) with a build default of one, so it can
  be turned off for a device class without a release, which a build constant
  could not do.
- **Keep the wire, swap the host.** The navigator sits behind a small
  interface (push, pop, replace root, present, back) and the web stays on
  `par` only, so an A-style host with a new turbo-shim could replace it.
- **What reopens this:** the G-2 result or the P1-4 pool-miss rate (question
  5); a Hotwire Android release that exposes its WebView client and channel
  trust decisions and makes stack pops follow the predictive-back gesture;
  or B's gaps costing well beyond section 6.

The spike code on `spike/p1-0-navigator` is discarded and **never merges**.
