# Contract issues found by lane B (android-navigator)

Spike only; never merged. Each item names what `mobile/spike/README.md` (or
the shared files) leaves open and what this variant does about it. Nothing
outside this directory was edited.

1. **Fresh start or relaunch.** The README asks for durable tab stacks so a
   relaunch after force-stop shows the same tab and top screen, but every other
   test method also starts a new process and expects tab roots. For example,
   `cookPresentation` ends with a recipe on the library stack, and
   `errorHttp500` then needs `par.link.recipe` on the library root. B treats
   `FLAG_ACTIVITY_CLEAR_TASK` (or `par.start_path`) on the launch intent as
   "start fresh" and clears the saved stacks. Without the flag, as in
   `appRelaunchVerify` or a launcher tap, it restores them. The README should
   state this signal so both lanes do the same thing.

2. **`wire` counts for B.** "`app` messages received from the visible WebView"
   is ambiguous when every push changes the visible WebView. B keeps one
   cumulative counter per event and counts a message only if its WebView is
   visible when the message arrives. `missingRoute` takes a delta of
   `visitRendered` across a push, so per-WebView counters would make that
   delta meaningless.

3. **`back` counts.** `OverlayBack` and the tab-root callback count their own
   `OnBackPressedCallback` events. Stack pops belong to the child
   FragmentManagers, so B counts them through
   `OnBackStackChangedListener.onBackStackChange{Started,Progressed,Cancelled,Committed}`
   (fragment 1.7+), once per pop. Programmatic pops, from a tab reselect or a
   `replace_root` proposal, count as well. `back_sent` counts only
   `OverlayBack` commits.

4. **Standby "neutral page".** The README says `/__spike/fixture` is fine. B
   preloads the SPA shell at `/` instead, because a JSON page would only save
   the cost of constructing the WebView. When the standby has finished loading
   and reported its first `visitRendered`, a push sends it
   `navigate {path, action: "replace"}` (`standby_mode: "navigate"`).
   Otherwise the push loads the URL into it (`standby_mode: "load"`). Both
   modes are recorded in `last_sample`, so the pool gate can be read per mode.
   Unverified: an unattached WebView may never run `requestAnimationFrame`.
   If so, the standby never reports `visitRendered` and every standby sample
   is `load`.

5. **`last_sample` extras.** B adds `transition_ms`, `rendered_ms` and
   `standby_mode`. Readers that ignore unknown fields are unaffected.

6. **`missing_route` fails by design.** P0-11a has no failure event, and the
   recipe document itself loads with 200. B therefore never shows its native
   error view for an unknown recipe, so `native_error_shown` will be `fail`.
   B does not read `window.__parSpike.events` to work around this, because
   that data is diagnostics, not wire.

7. **Cleartext scope.** Network security config works per domain, not per
   origin. Cleartext is allowed for `10.0.2.2` on every port; the channel
   audit needs 5006 and 5007 anyway.

8. **`par_locale` on the UA audit.** `par.start_path=/__spike/ua/<nonce>` gets
   `?par_locale=…` appended, and the server's 302 to `/` drops it. The web
   keeps the language chosen on earlier loads, so this is harmless in the
   fixed run order.

9. **`title_key` values.** `path-config.json` uses `nav.extract`, but the web
   locale files have `nav.extraction`. B ignores title keys and takes the tab
   labels from the web's `nav.extraction`, `nav.library`, `nav.planner` and
   `nav.shopping`.

10. **`hidden_api_audit` has no recording path.** The README says each lane
    records it, but a lane build has no emulator and no `serve.py` to post a
    sample to. What B can say: lint's `PrivateApi`, `DiscouragedPrivateApi`,
    `SoonBlockedPrivateApi` and `BlockedPrivateApi` checks report nothing.
    The app code uses no reflection. The app dex has no
    `addJavascriptInterface` reference. The only unusual WebView use is the
    harness-only `chrome://crash` load.

11. **Clock before API 35.** `SystemClock.uptimeNanos()` is API 35+. Below
    that, B uses `uptimeMillis() * 1e6` (same clock, millisecond resolution).
    CI runs API 35 and 36 only.
