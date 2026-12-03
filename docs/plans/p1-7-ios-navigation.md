# P1-7 implementation plan: iOS navigation shell

## 1. Goal and invariants

After sign-in, replace P1-6c's "Signed in as …" placeholder (`SignInViewController` / `SignInFlow.State.signedIn` on `t3/p1-6c1-ios-sign-in`) with the app's real shell. The shell is a `UITabBarController` whose tabs come from the server's path configuration. Each tab gets its own `UINavigationController`, built on first selection. The More tab is a native screen. Every web route is shown in its own `WKWebView`, signed in through the `X-PAR-Handoff` session handoff and driven over the `par` bridge. The design follows ADR 0001 Option B (an in-house navigator, no Hotwire). It ports the split the Android P1-3 navigator uses: pure logic, then WebView, then screens, then session. Every bug found in the Android reviews is designed out from the first line.

- **Pure logic first.** Path config, routing decisions, `ServerMount`, bridge codec, back, toast and retention policy, `ContentPath` and the handoff gate all live in Foundation-only types with no UIKit or WebKit import. UIKit and WebKit code only carries out the `NavCommand`s those types return.
- **One converter.** `ServerMount` converts between bridge paths and routes, exactly once per message. No other code checks a URL with a string prefix.
- **Bridge messages.** They are accepted only from the main frame of the exact server origin (scheme, host, port), and the check runs before the body is read. Every message gets exactly one reply, sent at once and before any side effect.
- **`X-PAR-Handoff`.** It is set in exactly one function, on a URL built from a code the app has just minted. It is never set in `decidePolicyFor`, a reload or a helper.
- **One data store per account.** Every `WKWebView`, sheets included, uses `WKWebsiteDataStore(forIdentifier:)` with the account's profile id, set on its configuration before the first load. Accounts are isolated by construction. A same-account sign-in reuses the store, so P2-11's offline queue survives. A store that is no longer used is deleted best-effort, and a failed delete never blocks. This mirrors Android's per-account WebView profiles (coordinator, 2026-12-03).
- **Visible proposer only.** Only the visible page (the top of the selected tab, or the sheet) may propose a visit. Every proposal from it leads to a visible result or a deliberate no-op.
- **Bridge level.** iOS advertises bridge 2 only in the slice that ships `pop`. Until then it stays at level 1.
- **Process rules.** Each PR stays at about 600 lines or fewer. Every string ships in English and Hebrew. Android PRs are not touched. Each iOS PR states "Android: P1-3 counterpart already merged" or says what differs.

## 2. Architecture

All paths are under `mobile/ios/PickARecipe/`.

**Pure layer (Foundation only, `Nav/`, `Bridge/`, `Session/`)**

| Type | Responsibility | Main API |
|---|---|---|
| `PathConfig` (struct) | Parses the compiled document. Merges every rule that matches, later rules winning, against path+query with the `#fragment` stripped (`NSRegularExpression` handles `(?i)`). Reads `par_presentation` first and ignores the Hotwire keys and unknown keys. Unknown `settings.schema` → incompatible. | `init(data: Data) throws`, `func rule(for route: String) -> RouteRule`, `var tabs: [TabSpec]`, `var bridge: Int` |
| `RouteRule`, `Presentation`, `TabSpec` | `Presentation { push, replaceRoot, modal, fullscreen, external, nativeAuth }`. The rule carries `tab`, `titleKey`, `pullToRefresh` and `readOnly`. A tab is `{id, root: String?}`, and `root == nil` for `native_root`. Only the five known ids are kept. | value types |
| `PathConfigLoader` (actor) | Fetches `GET {base}/api/app/path-config?bridge=N`, always sending N, with `If-None-Match` and redirects refused. Keeps a per-server cache written atomically. Falls back to the cache, then to the bundled `Resources/path-configuration.json`, on a 503, while offline or on a malformed body. Accepts a served `bridge` below N. | `func load(server: String, bridge: Int) async -> PathConfig` |
| `ServerMount` (struct) | Port of `ServerMount.kt`. Resolves dot segments, `%2e` included. Rejects `\`, control characters and `//`. | `route(bridgePath:) -> String?`, `bridgePath(route:)`, `url(route:) -> URL`, `contains(_ url: URL) -> Bool`, `static sameVisit(_:_:) -> Bool` |
| `VisitProposal`, `VisitAction` | `enum VisitAction { advance, replace, pop }`. An unknown wire value maps to `.advance`. | `init?(data: [String: Any])` |
| `NavRouter` (struct) | The whole routing decision: (proposal, `NavContext`) → `[NavCommand]`. The sheet check runs before rule matching. | `static func decide(_ p: VisitProposal, in ctx: NavContext, config: PathConfig, mount: ServerMount) -> NavCommand` |
| `NavContext` / `NavCommand` | The context is `{selectedTab, stackDepth, isSheet, sheetPresenterRoute, proposerIsVisible, currentRoute}`. Commands: `.push(route, rule)`, `.navigateInPlace(bridgePath)`, `.replaceRoot(tab, route)`, `.presentSheet(route)`, `.dismissSheet(thenNavigatePresenter: String?, refreshPresenter: Bool)`, `.pop(orReplaceWith: String)`, `.pushFullscreen(route)`, `.openExternal(URL)`, `.nativeAuth`, `.drop`. | enum |
| `BridgeCodec` | Strict envelope decode from the dictionary WebKit delivers. `bridge.ts` posts the **object** to `window.webkit.messageHandlers.par`, not a string: the Android "string-only" rule does not apply on iOS. `id`, `component` and `event` must be non-empty `String`s. `data` and `metadata` must be dictionaries and `metadata.url` a string. `metadata.v` must be an `NSNumber` that is not a `CFBoolean`, holding an integer ≥ 1; a level above the app's own is not rejected. Builds replies and scripts. | `static func decode(_ body: Any) -> Envelope?`, `static func reply(to: Envelope, data: [String: Any], url: String, v: Int) -> [String: Any]`, `static func rootReply(_ e: Envelope, handled: Bool)` |
| `Origin` | `{scheme, host (lowercased), port}`. Port 0 or nil becomes the scheme's default. Userinfo is rejected. | `init?(url:)`, `init(securityOrigin: WKSecurityOrigin)` (in the WebView layer), `==` |
| `AppUserAgent` | Builds `PickARecipeApp/<CFBundleVersion> (ios; bridge <N>)` and the `applicationNameForUserAgent` value: WebKit's default value (`Mobile/15E148`) followed by our token. | `static func applicationName(default: String?, build: Int, bridge: Int) -> String` |
| `AppBridge` | The levels the app speaks, raised to `1...2` in slice 9, only once every level-2 handler has shipped. `HandshakeCheck.bridgeLevels` reads from it. | `static let levels: ClosedRange<Int>` |
| `DocumentGate` (struct) | Opens on `didFinish` plus that document's first `visitRendered`, with no visibility shortcut. Holds an ordered, de-duplicated queue. Resets on each new document and on process death. | `mutating func reset()`, `finished()`, `rendered() -> [Emit]`, `enqueue(_:) -> Bool /*sendNow*/` |
| `BackPolicy` | Order: overlay → `app/back`, then pop, then nothing at a tab root (iOS has no system back). | `static func owner(overlayOpen: Bool, depth: Int, isSheet: Bool) -> BackOwner` |
| `ToastQueue` | Dedupe per `key` across WebViews over 10 s. An `error` toast stays until dismissed and later toasts queue behind it. | `mutating func offer(_ t: Toast, now: Date) -> Toast?`, `dismiss(now:) -> Toast?` |
| `Retention<Key>` | Cap of 8 plus the standby, least-recently-shown first. Never trims tab roots or the visible screen. | `touch(_:)`, `trimCandidates(protected: Set<Key>) -> [Key]`, `trimAll(protected:)` |
| `ScrollRestore` (struct) | Target offset, 1 pt tolerance, 15 s cap. Cancelled on a touch, a new document or a later `visitStarted`. | `mutating func step(current: CGFloat, now:) -> CGFloat?` |
| `ContentPath` | Port of `ContentPath.kt`: `safeNext`, and `routeOf` decoding as Flask routes (one percent-decode, merged slashes, `Unsafe` for `%2F`, `%5C` or a bad escape). | `static func safeNext(_:) -> String?`, `static func routeOf(_:) -> Route` |
| `WebSessionGate` (actor) | Single-flight mint through `AuthorizedClient`. Applies the 30 s rule, the 429 Retry-After wait in `Duration`, waited in full and retried silently (clamped to 1...60 s, the code lifetime), and the 4 KiB body / 512-character code caps. Classifies navigations. | `func firstLoad(next: String) async -> HandoffLoad?`, `func classify(_ url: URL) -> SessionVerdict /*proceed, rehandoff(next), signOut*/`, `func authExpired(next: String) async -> HandoffLoad?` |
| `HandoffLoad` | `{url, isMintOwner}`. Only the mint owner's load carries the header. Its `request` property is the only place `X-PAR-Handoff` is written. | `var request: URLRequest` |
| `AuthRecovery` (struct) | One gate call per burst across all screens, with attempt ids. A burst lands on `didFinish` at base+path or base+`safeNext(path)` after a 2xx response. The same screen reporting again → native sign-in. The timeout (25 s) starts when the handoff load is issued, not at the mint, so a Retry-After wait never expires it. | `mutating func report(screen:) -> RecoveryStep`, `landed(screen:, url:) -> [ScreenID]` |
| `WebProfile` | The data-store id for a session. With `account_id`: a deterministic UUID from SHA-256 of `server + "\n" + accountID`. Without one (a server older than #204): the session's `signInID`, so the store is fresh per sign-in. | `static func identifier(server:accountID:signInID:) -> UUID` |
| `StoreDeletionLedger` | A durable `UserDefaults` set of store ids still to delete. An id is added when its store is left (sign-out, server switch, revocation) and removed once `remove(forIdentifier:)` succeeds. At launch every pending id except the one in use is retried. | `add(_:)`, `pending()`, `remove(_:)`, `static func idsToDelete(pending:inUse:)` |

**WebView layer (`Web/`)**

| Type | Responsibility |
|---|---|
| `WebViewFactory` (`@MainActor`) | Every `WKWebView` comes from here, the handoff view and any standby included. It is created per session with that session's `WKWebsiteDataStore(forIdentifier: WebProfile.identifier(...))`, shared by all of its views, and never uses `.default()`. It installs the `par` handler in `WKContentWorld.page` and a `.atDocumentStart`, `forMainFrameOnly: true` script that checks `location.origin === <server origin>` and always writes `data-bridge-components` (`"page toast"`, empty when nothing is implemented, with a MutationObserver fallback). It sets the UA. Multiple windows are off and inline media is on. `func make() -> WKWebView`. |
| `ParMessageHandler` | `userContentController(_:didReceive:)`. Guards `frameInfo.isMainFrame`, then `Origin(securityOrigin) == server`, then `BridgeCodec.decode`. Anything else is dropped unread. No force casts. |
| `WebPage` (`@MainActor` final class) | Owns one `WKWebView` and its `generation` counter, `DocumentGate`, `overlayOpen`, `title`, `committedRoute`, `ScrollRestore` and pull-to-refresh state. API: `load(_ request: URLRequest)`, `reply(_:)` (never gated), `emitWhenReady(_ name: String, _ data: [String: Any])`, `navigate(bridgePath:action:onMissed:)` (1.0 s confirm through `visitStarted` or `visitRendered` plus `ServerMount.sameVisit`, else a cold load), `reloadCommitted()`. Scripts go through `callAsyncJavaScript("window.__par&&window.__par.receive(m)", arguments: ["m": obj], in: .page)`: arguments, never interpolated strings. The delegate checks `webView === self.webView && generation == g` in every callback. |
| `WebPage` navigation delegate | `decidePolicyFor navigationAction` (main frame): non-http(s) → cancel. Off-origin or outside the mount → cancel, and open externally only on `.linkActivated`. Same origin → `WebSessionGate.classify`, and an `external` rule → open externally. `decidePolicyFor navigationResponse` records 2xx for `AuthRecovery`. `didCommit` adds a second check: if `webView.url` is outside the mount, stop, then `goBack` when the back item is the last good URL, otherwise reload it; a non-GET also gets the `web_external_blocked` error toast. `webViewWebContentProcessDidTerminate` resets the gate and overlay, then reloads the committed route and scroll within a budget of 2 per minute, else shows a native error view. |
| `WebViewPool` | Capacity is configurable and **defaults to 0** (see the ADR question). `take()` returns only a standby whose gate is ready. It is discarded on `auth.expired`, a memory warning, a server change or a profile change. |
| `StoreRemover` (protocol) + `WebKitStoreRemover` | `func remove(_ id: UUID) async throws`. Calls `WKWebsiteDataStore.remove(forIdentifier:)` on the main actor, only after every view on that store is gone. |

**Screens layer (`Shell/`, `More/`)**

| Type | Responsibility |
|---|---|
| `ShellHost` (`@MainActor`, the `NavRouter` executor) | Owns `PageRegistry` (screenID → `WebPage`), `Retention`, `ToastQueue`, `AuthRecovery` and the selected tab. Carries out `NavCommand`s. Handles `app` events (`visitProposed`, `visitStarted`/`Rendered`/`Completed`, `page.title`, `overlayState`, `refreshDone`, `auth.expired`, `toast.show`), replying first. Unknown events get `{error: "unsupported"}`. `func openPath(_ route: String)` (used by More), `func signOut() async`. |
| `TabHostController: UITabBarController` | iOS 18 `UITab` with `viewControllerProvider`, so each tab's `ShellNavigationController` is built lazily. Reselecting a tab pops it to its root and releases the popped pages. |
| `ShellNavigationController: UINavigationController` | `navigationBar(_:shouldPop:)` emits `app/back` while an overlay is open. It is the delegate of `interactivePopGestureRecognizer` and, on the iOS 26 SDK, `interactiveContentPopGestureRecognizer`: no gesture begins while an overlay is open, and the delegate is set by hand so that fullscreen screens with a hidden bar can still swipe. `didShow` re-evaluates back ownership and visibility. |
| `WebScreenViewController` | Holds only `ScreenState {id: UUID, route, scroll, titleKey, isRoot, fullscreen}`. It attaches and detaches the page view in `viewWillAppear` / `viewDidDisappear` and releases it by id when it is really removed (`isMovingFromParent` or a dismiss). Title: `page.title` when one has arrived, else the localized `titleKey`. Holds the `UIRefreshControl` when the rule allows pull-to-refresh. |
| `WebSheetController` | A presented `UINavigationController` with `pageSheet` and detents `[.medium(), .large()]`, a grabber and a Close button. It stores its own screen id, and `isModalInPresentation = overlayOpen`. `presentationControllerDidAttemptToDismiss` emits `back`. The page is released in both `presentationControllerDidDismiss` and the completion of a programmatic dismiss. |
| `ToastWindow` | A pass-through `UIWindow` at `.alert + 1` above sheets and covers. It shows `ToastQueue`'s head and a Dismiss button for `error`. |
| `MoreViewController` | Native insetGrouped list: Tasks, Import, Cook log, Settings (each through `openPath`), Server & account (address in LTR isolates, Change server), Appearance (`overrideUserInterfaceStyle` on every window, persisted), Language (`openSettingsURLString`), Sign out (destructive, with a confirmation). |
| `AppCoordinator` (existing) | After `.signedIn` it builds a `WebViewFactory` for the session's profile, loads the path config and installs `TabHostController`. On sign-out, a server switch or revocation it tears down the shell, then records the old store in `StoreDeletionLedger` and deletes it best-effort. A same-account sign-in keeps the store. |

## 3. Slices (stacked PRs, about 600 lines or fewer each, tests included)

| # | Branch / scope | Files | Depends on | Lines |
|---|---|---|---|---:|
| 0 | `p1-7-0-subpath-refusal`: refuse sub-path servers | `Server/ServerURL.swift` (`hasSubPath`), `Screens/ServerPickerViewController.swift`, `App/AppCoordinator.swift` (a saved sub-path server opens the picker), `Localizable.xcstrings` ("Servers under a sub-path aren't supported yet", en and he), `ServerStoreTests.swift` | main | ~120 |
| 1a | `p1-7-1a-path-config` (pure) | `Nav/PathConfig.swift`, `Nav/PathConfigLoader.swift`, `Nav/ServerMount.swift`, `Tests/PathConfigTests.swift`, `Tests/ServerMountTests.swift` (port `ServerMountTest.kt`), `project.yml` (adds `contracts/generated/path-config.json` as a test resource) | main | ~560 |
| 1b | `p1-7-1b-bridge-core` (pure) | `Bridge/BridgeCodec.swift`, `Bridge/Origin.swift`, `Bridge/AppUserAgent.swift`, `Bridge/AppBridge.swift`, `Nav/DocumentGate.swift`, `Nav/NavPolicies.swift` (`BackPolicy`, `ToastQueue`, `Retention`, `ScrollRestore`), tests | main | ~580 |
| 1c | `p1-7-1c-session-gate` (pure) | `Session/ContentPath.swift`, `Session/WebSessionGate.swift`, `Session/HandoffLoad.swift`, `Session/AuthRecovery.swift`, `Session/StoreDeletionLedger.swift`, `Session/WebProfile.swift`, tests (`ContentPathTests` shares fixtures with `_safe_next`, `WebSessionGateTests` with a fake `AuthHTTPClient` and clock) | main | ~600 |
| 2 | `p1-7-2-router` (pure) | `Nav/NavRouter.swift`, `Nav/VisitProposal.swift`, `Tests/NavRouterTests.swift` | 1a, 1b | ~380 |
| 3 | `p1-7-3-webpage` | `Web/WebViewFactory.swift`, `Web/ParMessageHandler.swift`, `Web/WebPage.swift`, `Web/WebPage+Navigation.swift`, `Web/WebViewPool.swift`, `Web/StoreRemover.swift`, `Tests/WebPageTests.swift` (simulator, local HTML) | 1b, 1c | ~600 |
| 4 | `p1-7-4-tabs-stack`: tabs, push, replace_root, fullscreen, titles, retention, appResumed, pull-to-refresh | `Shell/ShellHost.swift`, `Shell/TabHostController.swift`, `Shell/ShellNavigationController.swift`, `Shell/WebScreenViewController.swift`, `Shell/PageRegistry.swift`, `Localizable.xcstrings` (all 13 `title_key`s, en and he), `Tests/ShellHostTests.swift` | 2, 3 | ~600 |
| 5 | `p1-7-5-sheets-toasts`: modal, toasts, overlay back | `Shell/WebSheetController.swift`, `Shell/ToastWindow.swift`, edits to `ShellHost` and `ShellNavigationController`, strings (Close, Dismiss, `web_external_blocked`), tests | 4 | ~480 |
| 6 | `p1-7-6-more` | `More/MoreViewController.swift`, `More/MoreRows.swift`, `More/AppearanceStore.swift`, strings, `Tests/MoreRowsTests.swift` | 4 (in parallel with 5) | ~420 |
| 7 | `p1-7-7-session-wiring`: handoff, re-handoff, sign-out, profile deletion, replaces the P1-6c placeholder | `App/AppCoordinator.swift`, `Shell/ShellHost+Session.swift`, `App/AppLifecycle.swift` (`sceneWillEnterForeground` → appResumed), `Tests/ShellSessionTests.swift`, `Tests/WebProfileIsolationTests.swift` | 4, 1c, P1-6c merged | ~550 |
| 8 | `p1-7-8-restoration` (optional): `stateRestorationActivity` per scene, covering server, selected tab, stacks and open sheet; ignored after a server change; cleared on sign-out | `Shell/ShellRestoration.swift`, tests | 7 | ~300 |
| 9 | `p1-7-9-bridge-2`: level 2, after the coordinator freezes it and the iOS handlers for all of it (pop, P2-2 components, P1-9 `language`/`localeChanged`) are on main | `Bridge/AppBridge.swift` (`1...2`), `Server/HandshakeCheck.swift` (reads `AppBridge`), `.bridge-level` = 2, `Resources/path-configuration.json` (rerun `python scripts/export_path_config.py`), `NavRouter` pop branch enabled, tests | 4, 5 | ~200 |

**Parallel tracks.** Slices 0, 1a, 1b and 1c start together on main: they are pure, and 0 is small. Slice 2 can start once 1a and 1b exist. Slice 3 needs 1b and 1c, so 2 and 3 run in parallel. Slices 5 and 6 run in parallel after 4. Slice 7 also waits for P1-6c3 to merge, because it edits the same `AppCoordinator` branch point. Before pushing any slice, diff it against main for files outside `mobile/ios` (lesson from #154 and #155). The mobile-impact label is none of the native-both kind: until P1-11, each PR states "Android: P1-3 counterpart in mobile/android-next".

## 4. Designed out from the start

| Android PR | Bug | iOS design choice |
|---|---|---|
| #155 fa671c7 | The bridge decoded `message.data` before the frame and origin check; an iframe's ArrayBuffer crashed the app | `ParMessageHandler` guards `isMainFrame`, then `Origin(securityOrigin)`, then `BridgeCodec.decode(Any)`, which returns nil for any non-dictionary. A pure `accepts(isMainFrame:origin:)` is unit-tested. |
| #155 fa671c7 | The standby was "ready" on `visitStarted` and adopted the wrong screen | `DocumentGate` requires `didFinish` plus the first `visitRendered`, with no visibility shortcut. Every warm handover is `navigate` with a 1 s confirm, falling back to a cold load. The pool defaults to 0. |
| #155 fa671c7 | Foreign POST documents were adopted as the screen | `decidePolicyFor` sees POSTs and cancels anything outside the mount. `didCommit` re-checks, then goes back or reloads. `committedRoute` is set only from `ServerMount.route`. |
| #155 32edc83 | Sub-path servers passed the handshake and then broke | Slice 0 refuses them in the picker and on restore. `ServerMount` is kept for later. |
| #155 d7ffb25 | `appResumed` was dropped on a loading document | `emitWhenReady` queues the event in the gate and flushes it once. |
| #155 d7ffb25, 32edc83 | Scroll restore ran once, on a skeleton page | `ScrollRestore` retries every 100 ms with a 15 s cap, cancelled on drag, a new document or a later visit. |
| #155 d7ffb25 | Mixed bridge and route paths; dot segments not resolved | One `ServerMount`, crossed exactly once, ported together with its tests. |
| #156 a9895d44 | Toolbar Back in a sheet popped the tab stack beneath it | The sheet is its own presented navigation controller. Its Close button only calls `sheet.back()`. |
| #156 a9895d44 | Material's own back dismissed the sheet past an open overlay | `isModalInPresentation = overlayOpen`, and `didAttemptToDismiss` emits `back`. |
| #156 a9895d44 | A dismissed sheet leaked its WebView, because the lookup went through a destroyed child | The sheet stores its own screen id and releases it on both dismiss paths. |
| #157 6e7df7ad | Toasts behind a sheet could not be tapped | `ToastWindow` is a pass-through window above everything presented. |
| #157 ddb0fe59, 6e7df7ad | Sign-in recovery declared success before the page landed; a stale result still loaded | `AuthRecovery` uses attempt ids and lands on `didFinish` of the matching `WKNavigation` after a 2xx response, with no `didFail`. |
| #157 dcac6218 | A non-visible page could propose visits; replies came after side effects; a later toast erased an unread error | `NavContext.proposerIsVisible` maps a hidden proposer to `.drop`, but it still gets a reply. The reply is sent synchronously before dispatch. `ToastQueue` holds errors. |
| #157 (found in reading) | A modal close (`replace` from the sheet) loaded the parent inside the sheet | `NavRouter` checks `isSheet` first: `replace` or `pop` from a sheet → `.dismissSheet(thenNavigatePresenter: path ≠ presenter ? path : nil, refreshPresenter: true)`. |
| #157 (found in reading) | No `pop` branch: at bridge 2, cook exit pushed a stale screen | `VisitAction` is an exhaustive enum, and `pop` is implemented and tested before slice 9 raises the level. |
| #157 (found in reading) | `replace_root` dropped the target while the root URL was still empty | The root records a pending route. With no committed document yet it loads cold (through the gate on the first load). |
| #157 (found in reading) | `replace_root` to More returned silently | It selects More and pops to its root. The path is logged and ignored. |
| #157 pitfall | A missing `data-bridge-components` means "everything is supported" | `WebViewFactory` is the only way to create a `WKWebView` and always writes the attribute. A test checks that `alert`, `menu` and `select` are not declared. |
| design gap | iOS sheets leave the presenter visible, so it never refetches | After every sheet dismiss, `refresh` goes to the presenter through the gate. |
| #147 720a9903 | Several tabs reported `auth.expired`; the second report signed out and wiped the IndexedDB queue | `WebSessionGate` is single-flight and joiners get a plain reload. `AuthRecovery` makes one call per burst. Expiry alone never signs out. |
| #147 720a9903 | `/%61uth`, `//auth` and `/%6Cogout` slipped past the encoded-path checks | `ContentPath.routeOf` decodes as Flask does. An ambiguous path that leniently reaches `/logout` → sign out. App links under `/auth` are refused. |
| #147 3bbed216 | Reload loop and sign-out on a guess after a failed mint | The 30 s window counts failed mints. Within it, `/login` proceeds and `auth.expired` returns nil (native sign-in). |
| #147 (unflagged) | The Retry-After cap clamped seconds against milliseconds | Waits are `Duration`. Tested with 0, 1, 9, 11, an HTTP-date and garbage. |
| Android main | A burst timeout of 10 s threw away a minted code unspent, adding to the 5-code cap | The burst timeout (25 s) starts at the handoff load, after any Retry-After wait, so a minted code is never abandoned by it. |
| #147 vs #144 | A mint 401 signed out after a replay 401 | `SessionError.expired` → sign-in; the store is kept for the same account. `refreshFailed`, `transport` or a 5xx → plain failure, and the session is kept. |
| #147 / Android main | The purge was unwired, cleared cookies only, and depended on a hot Flow; ordered deletes kept leaving interleaving holes | No purge gate. Each account has its own store, so isolation doesn't depend on delete ordering. Deletion is cleanup only: after tear-down, recorded in `StoreDeletionLedger`, retried at launch. |
| #148 | The appearance choice only reached the More screen | `overrideUserInterfaceStyle` on every window also reaches `WKWebView` content. More is wired as the tab root in slice 6. |
| #154 344ab24, #155 4f4f121 | Rebase regressions outside the platform directory | Diff each slice against main outside `mobile/ios` before pushing. |

## 5. Required behaviours

**visitProposed** (`NavRouter.decide`, after `mount.route(bridgePath:)` exactly once; a nil route goes external):
- A proposal from a hidden page → `.drop`, but the reply is still sent.
- **From a sheet:** `replace` or `pop` → dismiss the sheet. The sheet's WebView never navigates. The presenter is navigated in place if its route differs, then gets `refresh`. `advance` from a sheet with a push rule → dismiss the sheet, then push on the current tab (Android parity). `advance` with a modal rule → replace the sheet.
- **`advance`:**
  - `push` → a new screen on the **current** tab, whatever the rule's `tab`.
  - `fullscreen` → push with `hidesBottomBarWhenPushed` and the nav bar hidden. The interactive pop stays enabled through our delegate.
  - `replace_root` → dismiss any sheet, select the rule's tab (or stay), pop to the root, then `navigate(replace)` on the root with a cold-load fallback. The pending route is kept when the root has no document yet.
  - `modal` → dismiss any open sheet, then present the new one in the completion.
  - `external` → `UIApplication.open`.
  - `native_auth` → the re-handoff path.
- **`replace` with a push rule:** `navigate(replace)` on the same page. Pull-to-refresh and the title are re-evaluated on its `visitStarted`.
- **`pop` (bridge ≥ 2):** a stack deeper than 1, or a fullscreen screen → `popViewController`. With a single screen → `navigate(path, replace)`, else a cold load.

**Session handoff and re-handoff:**
- **First load.** `WebSessionGate.firstLoad(next:)` calls `POST /api/mobile/web-session` through `AuthorizedClient` with no redirects. The tab's root gets `webView.load(HandoffLoad.request)`, which carries `X-PAR-Handoff: 1` on the canonical base.
- **`/login`.** A main-frame navigation to `/login` gives `.rehandoff(lastContentPath)` unless a mint is running or finished within the last 30 s. In that window `.proceed` lets the web login show, and `auth.expired` returns nil, which shows native sign-in.
- **`/logout`.** It is cancelled, then `ShellHost.signOut()` runs: `SessionManager.signOut`, then tear-down and store deletion, then sign-in.
- **429.** As AGENTS.md says: wait the server's Retry-After (clamped to 1...60 s) and retry silently. A sign-out, server change or newer generation cancels the wait.
- **Waiting screens.** Once a burst lands, the waiting screens reload their own routes. Screens retained on `/login` reload too.

**Profiles:**
- **Assignment.** `WebProfile.identifier` is computed when the shell starts for a session. Every `WKWebView` of that shell, sheets and the handoff view included, gets the store on its configuration before its first load.
- **Same account again.** After an expiry, a 401 or a fresh sign-in, the same server and `account_id` give the same id and the same store. Cookies, localStorage and IndexedDB survive.
- **Leaving a store.** On sign-out, a server switch or revocation: tear down every `WebPage` and the pool, then `ledger.add(old)`, then `try? await remover.remove(old)`, then `ledger.remove(old)` on success. A failure is retried at the next launch, never in a blocking path. An account switch leaves the old store the same way.
- **Handoff guard.** A `web-session` reply whose `account_id` is present and differs from the session's is refused, so no account's cookie lands in another account's store.
- **Test.** `WebProfileIsolationTests` runs offline on the simulator with `loadHTMLString` and `baseURL` `http://localhost`:
  - A and B never see each other's cookie, `localStorage` or IndexedDB;
  - A, then an expiry, then A again keeps the shopping-queue key;
  - after sign-out the old store's id is gone from `WKWebsiteDataStore.fetchAllDataStoreIdentifiers()`.

**Sub-path servers.** The picker and restore refuse them (slice 0). `ServerMount` still carries a prefix, and its tests cover the prefixed cases.

**Sheets.** One sheet at a time, with detents `.medium()` and `.large()`, a grabber and a Close button. Close or swipe with an overlay open → `back`. A push or `replace_root` dismisses the sheet first. The page is released on both dismiss paths. The presenter is refreshed after every dismiss.

**Back and the interactive pop.** `BackPolicy` decides. While the visible page's overlay is open, neither `interactivePopGestureRecognizer` nor `interactiveContentPopGestureRecognizer` begins, and the back button emits `back`. `back` is never sent for a cancelled swipe. Ownership is re-evaluated on every `overlayState`, push or pop, tab switch, sheet change and reload (a reload resets `overlayOpen`).

**appResumed.** On `sceneWillEnterForeground` after a real background (not at first launch, not on `didBecomeActive`), `emitWhenReady("appResumed")` goes to every registered `WebPage` and the standby.

**Toast dedup.** `ToastQueue.offer` drops a `key` already seen within the last 10 s from any WebView. An error toast stays until Dismiss, and the next toast waits behind it. Toasts render in `ToastWindow`.

## 6. Test plan (XCTest; the only build is CI's "iOS app (simulator)" job)

- **0:** Normalising a sub-path is refused, and a saved sub-path server reopens the picker. Hebrew string present.
- **1a:**
  - The golden `contracts/generated/path-config.json` parses: tabs in order, More as a native root, every parity route maps to its `par_presentation`.
  - The fragment is stripped. A query still matches. Later rules win. Unknown keys are ignored. An unknown schema throws. `bridge` and `schema` are read as numbers.
  - Loader: 200 with an ETag, then a 304; a 503, offline and malformed bodies each fall back to the cache, then to the bundled copy; `bridge` is always sent; redirects are refused.
  - `ServerMountTest` cases: `%2e%2e`, `\`, `//`, control characters, `sameVisit`.
- **1b:**
  - Codec: id, component and event as empty or non-string; `data` not an object; `v` as a `Bool`, a string, 0 or 1.5; a higher `v` accepted.
  - Reply echo. Script arguments are passed, never interpolated.
  - `Origin`: default ports and case.
  - UA: the string matches `APP_UA_PATTERN`, copied as a test constant from `app-mode.ts`, and keeps `Mobile/15E148`.
  - `DocumentGate`: `visitStarted` does not open it; reset; de-duplicated flush.
  - `BackPolicy` table. `ToastQueue`: dedupe window, error hold, queueing.
  - `Retention` protection and least-recently-shown order. `ScrollRestore` cancel paths.
- **1c:**
  - `ContentPath` fixtures shared with `_safe_next`, plus the `/%61uth`, `//auth` and `/%6Cogout` cases.
  - Gate: single flight (joiners get a plain load); the 30 s window counts failures but not cancellations; Retry-After values 0, 1, 9, 11, an HTTP-date and garbage; body and code caps; `expired` vs `refreshFailed` mapping; no header on a joiner's load.
  - `AuthRecovery`: one call per burst, the same screen reporting twice → sign-in, a stale attempt ignored, timeout longer than the mint's worst case.
  - `StoreDeletionLedger` survives a re-init, and `idsToDelete` never returns the store in use. `WebProfile` is deterministic, separates accounts and servers, falls back to the sign-in id, and is pinned by a known vector.
  - The gate refuses a `web-session` reply for another account.
- **2:** `NavRouter` table tests:
  - Every presentation × action × {tab, sheet, fullscreen}.
  - Replace from a sheet gives a dismiss, not an in-place navigation.
  - Pop at depth > 1 and at depth 1.
  - A push rule with another `tab` still lands on the current tab.
  - A hidden proposer → drop. An unknown action → advance. A route outside the mount → external.
- **3 (simulator):** `WKWebView` with local HTML at `http://localhost`:
  - The `data-bridge-components` attribute is present and empty-safe, and absent in an iframe.
  - An iframe's `postMessage` is dropped.
  - A reply arrives before `didFinish`. Emits are queued until rendered.
  - `navigate` with no confirmation calls `onMissed`.
  - An off-mount navigation is cancelled, and a `didCommit` foreign URL triggers a go-back.
  - `navigator.userAgent` contains the token.
  - The pool is empty at capacity 0.
- **4:**
  - `ShellHost` with fake pages: lazy tab creation, reselect pops to root and releases pages.
  - `replace_root` with an empty root loads cold.
  - Retention trims the least-recently-shown screen, never a root, and keeps the route and scroll.
  - `appResumed` fan-out.
  - Every `title_key` in the golden config resolves in en and he; this also catches ADR gap 5.
  - Pull-to-refresh is attached per rule and its spinner ends on `refreshDone` or a timeout.
  - A test hosts the tab controller in a key window and checks `document.visibilityState` for another tab and for a covered screen.
- **5:** A sheet replaces a sheet. Release on a programmatic dismiss and on a swipe (by calling the delegate). `isModalInPresentation` follows the overlay. The presenter gets `refresh`. A toast is shown in `ToastWindow` while a sheet is up.
- **6:** The More rows' routes equal the golden config's rules with `tab: more`, in order. Appearance persists and applies to windows. The address is wrapped in LTR isolates. Sign out needs confirmation.
- **7:** A full session run with fake clients:
  - The first load's request carries the header and other loads do not.
  - `/login` → re-handoff, then within 30 s proceed.
  - `/logout` → sign-out, store deletion, sign-in.
  - Mint 401 or `expired` → sign-in with the store kept; `refreshFailed` → no sign-out.
  - The profile isolation test (offline).
  - Pending deletions are retried at launch and never block the first WebView.
  - The P1-6c `AppCoordinatorTests` are updated for the new success path.
- **8:** A round trip of the encoded activity. Ignored when the server changed. Cleared on sign-out.
- **9:** `HandshakeCheck.bridgeLevels == 1...2`. The bundled config equals the golden copy at bridge 2 (`export_path_config.py --check` in the Server tests job). The UA says `bridge 2`. Pop end-to-end through `ShellHost` for cook exit and post-delete.

## 7. Coordinator decisions (2026-12-03)

1. **ADR 0001:** proceed with pool capacity 0, fullscreen as a push, and the presenter refreshed after a sheet. The iOS addendum to ADR 0001 comes later.
2. **Bridge level:** level 2 was frozen on 2026-12-03, when Android #221 raised the app to 2. It holds `alert.confirm`, `menu.show`, `select.show`, `theme.set`, share, clipboard and haptics (the P2-1 contract), `visitProposed` action `pop`, and `language` and `localeChanged`. Any later addition is level 3. iOS stays at level 1 and `pop` lands tested but disabled. Slice 9 raises the pin to 2 only once the iOS handlers for all of level 2 are on main, which includes the iOS halves of P2-2 and P1-9.
3. **Visit-failure event:** ship without it.
4. **Standby route:** none while the pool is 0.
5. **Account data:** `token-pair` and `web-session` carry `account_id` (#204; iOS reads it in #217). A later decision replaced the purge with per-account profiles, to match Android: one `WKWebsiteDataStore` per server and account, reused by the same account, and deleted best-effort when left. A server without `account_id` gets a store per sign-in.
6. **Title key:** `parity.yaml` changes `nav.extract` to `nav.extraction`, in a separate small PR with a server test that every `title_key` resolves in `en.ts` and `he.ts`.
7. **`Sec-Fetch-Site`:** check it on the simulator at slice 7. If WebKit sends anything other than none, same-origin or no header, report it to the coordinator before changing `ui/app.py`.
8. **Sub-path servers:** refuse them (slice 0). Not on the roadmap.
