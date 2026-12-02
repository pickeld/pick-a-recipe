# Contract issues found by the android-hotwire lane

Lane A did not edit `shared/`, `harness/` or the workflow. Each item below says
what lane A did instead. Nothing here was run on an emulator, so each item is
read from the code, not observed on a device.

## 1. `back_restore` reads `scroll` without a visit or a back

The README says to read `scroll` "after each visit and each back". But
`backRestore` scrolls with `scrollWeb()` and then reads `scrollTop()` at once,
with no visit or back in between. A status that follows the contract
literally still shows the scroll from the last visit (usually 0). The
scroll error check then fails for reasons unrelated to restore.

What lane A did: after each touch-up it polls `window.__parSpike.scroll()`
every 150 ms until the value stays the same twice. A fling can still be
moving 600 ms after the swipe, which is when the harness reads, so the value
can still be stale. Suggestions: the harness could wait until `scroll` stops
changing, or compare against the restore report's own
`last_visit.restore.scroll.expected`.

## 2. Persistence conflicts with every test starting a fresh process

`run-android.sh` runs each method in a new process, and most tests use
`launch()` with `CLEAR_TASK`. Neither the process nor the intent can tell a
fresh launch from a relaunch after force-stop, so an app that persists "the
selected tab and each tab's stack" restores the previous test's screens at
every launch. For example, `errorHttp500` runs after `appRelaunchVerify` with
a persisted library stack of `[/library, /library/<id>]`. If every tab's
stack were rebuilt, `openTab(TAB_LIBRARY, READY_LIBRARY)` would show the
recipe and time out waiting for `par.ready.library`.

What lane A did: it persists every tab's stack, but rebuilds only the
selected tab's stack; the other tabs open at their roots. Reselecting the
restored tab clears it, because that is Hotwire's
`clearNavigationOnTabReselection`. Nothing is restored when `par.start_path`
is set. Suggestion: a `par.fresh` extra that the harness sets on every launch
except `appRelaunchVerify`, or a statement of exactly what a relaunch must
restore.

## 3. Frame decisions on TurboSessionChannel can only be inferred

`probe.frame_accepted` has to cover `TurboSessionChannel` too. In
hotwire-native-android 1.4.1 that channel is `internal`, and the app sees its
decisions only through `HotwireLogger` lines. A refusal line carries
`isMainFrame`, but an acceptance line (`javascriptMessageUnknown`, name `log`)
does not. Hotwire checks the main frame before it dispatches, so an accepted
message should be a main-frame one. The status counts any Turbo acceptance
beyond one per main-frame probe load as `frame_accepted`, and reports the raw
counts under `probe_channels.turbo`.

Also, `ParBridge` is installed only for the allowed origin, so the
cross-origin iframe never sees `window.ParBridge` ("no channel visible").
`probe_channels.par.refused` therefore counts only the same-origin iframe.

## 4. Envelope of native → web events

The README lists `back` with data `{}`. AGENTS.md says every message carries
`id` and `data.metadata`, but `window.__par.emit(name, object)` cannot take an
`id`. Lane A sends `emit("back", {metadata: {url, v: 1}})` with no `id`. The
README should say which form is correct.

## 5. Hotwire sends native requests outside the WebView

When the shim reports a failure with status 0 (a dropped connection),
Hotwire's `turbo.js` calls `visitRequestFailedWithNonHttpStatusCode`. Hotwire
then fetches the visit's URL itself with OkHttp, to look for a cross-origin
redirect. That request carries OkHttp's default user agent (not ours) and the
WebView's cookies. In `error_offline` it also consumes the one-shot document
fault for `/library/<id>` before Retry. The error view should still appear,
but `requests.jsonl` will show that request. Not a contract change, but the
UA audit only checks the first document request, so it will not catch this.

## 6. `par_locale` is lost across a server redirect

`/?par_locale=en` redirects to `/login`, and the Flask redirect drops the
query, so the sign-in page never sees `par_locale`. This is harmless today,
because `signin` runs only in English and later tabs load their roots with
the parameter. A Hebrew sign-in would come up in the browser's language.
