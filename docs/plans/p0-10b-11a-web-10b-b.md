# Plan: P0-10b (app-mode shell) + P0-11a (navigation seam)

Build from origin/main in parallel; merge 10b-A → 10b-B → 11a. Both cards amend UNSHIPPED bridge level 1 (no api_level bump). 11a updates after 10b-B lands: keep both sets of contract changes and regenerate types from the combined contract (never hand-resolve generated diffs).

## 10b-A — Server and build (~110–160 lines)
Owns: ui/app.py (spa_catch_all ~:2975), tests/test_mobile_api_caching.py, ui/frontend/vite.config.ts, scripts/check-dist-assets.mjs (new), and only a "Check dist assets" step right after Build in .github/workflows/ci.yml (Web UI job).
- Keep explicit routes, unknown-API JSON 404 and existing-file serving in order. Before the SPA fallback, classify the missing path with posixpath.normpath; if it is `assets` or starts with `assets/`, return 404 with Cache-Control: no-store (not the shell). Use the normalized path only for classification; keep Flask's existing file-serving guard. Tests: GET and HEAD for a missing hashed file, a path normalizing into assets/, the directory itself; keep existing immutable/conditional/deep-link checks; `/assets-old` still falls back to the shell.
- Vite 8: build.rolldownOptions.output — entryFileNames and chunkFileNames `assets/[name]-[hash:8].js`, assetFileNames `assets/[name]-[hash:8].[ext]`. Checker reads the raw `_HASHED_ASSET` literal from ui/app.py, recursively checks EVERY file under dist/assets against it (full dist-relative POSIX path, fullmatch), fails listing offenders; also fails on missing/empty assets dir or unreadable regex; resolves paths relative to the script, not cwd.
PR mobile note: no native source change; future WebViews get a non-cacheable 404 for missing chunks instead of HTML.

## 10b-B — App-mode shell (~490–590 lines)
Owns: AGENTS.md, the `components` section of contracts/bridge-contract.json, scripts/gen-bridge.mjs, ui/frontend/src/lib/native/gen-bridge.test.ts, the generated bridge-types.ts. Leave bridge.ts runtime and root events alone.
- Contract & chrome: AGENTS.md says level 1 stays open only until the first native build ships. normalize() accepts `components.<name>.events.<event>` with the root payload-schema validator; keep `{}` for components without events, reserved `app` name, collision checks. Add page/title {title: string, required}. Replace the refusal test with acceptance + malformed cases (reserved `metadata`, cross-component/root payload-name collision). Regenerate; keep CI stale check.
- AppShell (components/app-shell.tsx): share the hosts and outlet between branches. App-mode renders a padded <main> with DOCUMENT scrolling (no inner overflow-auto) so native pull-to-refresh can detect top. Omit SidebarProvider, SidebarInset, AppSidebar and the header. Keep JobFailureNotice, KitchenLive, RecipePreviewHost, TimerTray, SousChefBubble and the outlet Suspense. Toaster stays in App.tsx; 10b-B does NOT edit App.tsx or app-sidebar.tsx.
- Titles: pure src/lib/route-titles.ts (exact + parameterized mapping); route-titles.test.ts compares all patterns/keys with contracts/parity.yaml and tests concrete parameterized paths (cook ≠ recipe detail). Parse YAML in tests only with a declared `yaml` devDependency. src/hooks/use-page-title.ts posts translated title in app-mode on change (incl. locale change) and on each new screen even if text unchanged. Call from the shell, cook-mode-page.tsx and shared-recipe-page.tsx; leave job page's document.title alone.
- index.css: `html.native-app` block after the base layer: overscroll, tap highlight, touch-callout, selection off for chrome; preserve selection/copy in recipe content (incl. bare routes) and editable controls. Leave Tailwind hover alone.
- Gate NotificationsCard (components/settings/notifications-card.tsx) in app-mode before its browser-only hooks mount.
- main.tsx: browser SW registration/polling unchanged. App-mode: capture the initial controller, skip registration, unregister existing workers, delete only `workbox-precache-` caches; reload once after cleanup if the page was controlled. Shared timestamped sessionStorage reload guard also used by a `vite:preloadError` handler (both modes); if storage unavailable or guard declines, don't reload and don't suppress the error. Log cleanup errors; startup proceeds.
- api.ts: set a module flag before post('app','auth.expired',{}) so concurrent 401s notify once per document; if post returns false use the existing /login redirect. Always throw ApiError; keep browser redirect and handle401 opt-outs. Update comments in api.ts and hooks/use-session.ts.
- Playwright: owns ui/frontend/package.json, package-lock.json, tsconfig.test.json (or a tsconfig for e2e), ui/frontend/.gitignore, playwright.config.ts, e2e/browser.spec.ts, e2e/app-mode.spec.ts, e2e/fixtures.ts. Add @playwright/test; type-check config/specs, not in node:test glob. Serve built dist via `vite preview` on 127.0.0.1:4173 strict port. Projects: `browser` desktop Chromium; `app-mode` Pixel 7 + ' PickARecipeApp/100 (android; bridge 1)'. ParBridge recorder via addInitScript; context.route for API fixtures; block Socket.IO polling + WebSocket. Assert browser sidebar + active SW; app-mode: content renders without sidebar/header/logout, a page/title envelope arrives, /api/me 401 emits exactly one auth.expired without visiting /login. Leftover-worker case: seed the real built worker from a same-origin non-SPA page, prove it controls, load the app, check one recovery reload, zero registrations, unrelated caches preserved. Keep fresh-context auth assertions separate from the seeded-worker test.
- CI: only Playwright cache/install/test/report steps: cache ~/.cache/ms-playwright keyed by OS, arch, lockfile; `npx playwright install --with-deps --only-shell chromium`; run specs after Build and 10b-A's asset check; upload HTML report on failure. Preserve existing generator and test-type checks.
PR mobile note: no Swift/Kotlin yet; P1-3/P1-7 must inject the transport before web startup, consume page/title and app/auth.expired, supply native chrome and sign-in, use WebViews without a PWA worker. Web push settings hidden until native push.

## 11a — Navigation seam (~490–590 lines)
Owns: only the root `events` section of the contract + its generated root types, bridge.test.ts, tests/test_parity_contract.py, and the files below. Does NOT edit gen-bridge.mjs, app-shell.tsx, main.tsx, CI or package files.
- Wire: visitProposed {path, action: 'advance'|'replace'}; visitStarted/visitRendered/visitCompleted {path}; overlayState {open: boolean}; refresh, refreshDone, back stay {}. New inbound `navigate` {path required, action optional, default advance} via __par.emit (no new bridge method). Require navigate and visitProposed in the parity test (REQUIRED_EVENTS); fix the existing bridge test that sends an empty overlayState.
- src/lib/native/navigation.ts (pure TS, relative .ts imports): register a browser navigator with identity-safe cleanup. appNavigate → navigator in browser, posts visitProposed in app-mode. handleNativeNavigate validates runtime action and a local root-relative path (reject //, cross-origin resolution, malformed/reserved destinations; keep query+hash) and calls the router directly (never echoes a proposal). installNavigation({invalidate}) subscribes navigate, back, refresh; await invalidate, report rejection, post refreshDone in finally; returns teardown; inert in browser mode.
- Links: document capture interceptor for unmarked anchors: unprevented primary click, no modifiers, same-origin route, target absent/_self, no download, no data-native-ignore / data-app-link; exclude /api, /auth, /logout, /socket.io and descendants; leave same-page hash jumps. Only cancel the click after successful dispatch (transport missing → normal behaviour). components/app-link.tsx wraps <Link data-app-link>, runs the caller's handler first, respects replace, reloadDocument and click exclusions, else React Router browser behaviour. Adopt AppLink on Library's recipe card (library-page.tsx) as the concrete integration. Not a bulk migration.
- Lifecycle: App.tsx keeps BrowserRouter; mount components/native-navigation-host.tsx immediately inside it, OUTSIDE the outer Suspense: installs router callback + bridge listeners, uses useQueryClient for refresh, posts visitStarted on first and later committed locations. Add a pathless layout rendering <Outlet /><RenderedMarker /> as a child of the AppShell route with all shell routes beneath it (marker inside the shell's inner Suspense without editing AppShell). Group /login, /setup, /s/:token and cook under a second marked pathless layout inside the outer Suspense; wildcard redirect outside both. Marker: one cancellable rAF from a layout effect, then post visitRendered then visitCompleted for pathname+search+hash. Dedupe effect replay, not historical URLs; superseded/redirect-only locations must not report rendered.
- Overlays: src/lib/native/overlay-stack.ts LIFO stack, idempotent releases, synchronous overlayState posts only at 0↔1. back requests closure of the top entry (doesn't pop before UI confirms; no history navigation when empty). After a successful proposal, close transient DropdownMenu/Select roots (not dialogs/sheets). components/ui/use-overlay.ts: layout-effect registration, stable ordering, latest close callback. Wrap roots of Dialog, Sheet, AlertDialog, DropdownMenu, Select in components/ui/*.tsx preserving controlled callbacks, uncontrolled defaultOpen and browser Radix behaviour. Exclude Tooltip. StrictMode: no duplicates/leaks.
- Tests: navigation.test.ts and overlay-stack.test.ts (fake adapter via setAdapter, UA stubs, mock timers): malformed inbound paths/actions, no echo, click exclusions and transport fallback, refresh rejection, LIFO/back, transient closure, teardown. DEFER Playwright specs (recipe-card visitProposed with unchanged URL, dialog overlayState, lifecycle ordering) until 10b-B's harness is on main.
PR mobile note: P1-3/P1-7 drive the native stack from proposals + parity table, send navigate only to a ready WebView via __par.emit, use visitRendered/refreshDone/overlayState for readiness, refresh and back.

## Validation
Each piece: `cd ui/frontend && npm ci && npm test && npx tsc -p tsconfig.test.json && npm run lint && npm run build`; from root `node scripts/gen-bridge.mjs --check`. 10b-A also `node scripts/check-dist-assets.mjs` and `python -m pytest -q tests`. 10b-B also `npx playwright install --with-deps --only-shell chromium && npx playwright test`. 11a also `python -m pytest -q tests/test_parity_contract.py`.

## Changes from the plan

Applies to 10b-B only.

- Selection (index.css): instead of marking recipe content as selectable,
  selection and the long-press callout are turned off only on interactive
  controls (buttons, links, labels, nav and ARIA control roles). All other
  text, recipe content on shell and bare routes included, stays selectable;
  inputs, textareas and contenteditable are explicitly selectable.
- Titles: `titleKey` matches exact patterns from parity.yaml instead of path
  prefixes, so a path no route serves (e.g. `/jobs/x/y`) gets `nav.app`. The
  router redirects such paths to `/`, so no screen changes.
- NotificationsCard: an app-mode wrapper returns null before the browser-only
  component (and its hooks) mounts.
- main.tsx: if unregistering the worker fails, the error is logged and no
  recovery reload happens (a reload would land under the same worker). The
  reload guard allows one automatic reload per tab per 60 s.
- Type-check: the specs and playwright.config.ts are added to
  tsconfig.test.json, which CI already type-checks; the CI step is renamed
  "Type-check tests". route-titles.test.ts is added there too.
- Playwright retries once on CI.
- The lockfile was written with npm 11; npm 10 drops the `libc` fields the
  existing lockfile carries.
- Local validation installed Chromium without `--with-deps` (no root in the
  dev container); CI keeps `--with-deps`.

### Review fixes (coordinator, 2026-12-02)
- Rebased onto 10b-A (`feat/p0-10b-a-asset-404`); CI order is Build → Check dist assets → Playwright steps. This branch's PR stacks on 10b-A.
- iOS pull-to-refresh: only `overscroll-behavior-x: none` everywhere; `overscroll-behavior-y: none` only on `[data-platform='android']` (WebKit maps root overscroll onto the WKWebView bounce that UIRefreshControl needs). Verify on device in P1-3/P1-7.
- `auth.expired` flag re-arms on any successful response, so a later expiry in the same document is reported again.
- The reload guard moved to `src/lib/reload-guard.ts` (injectable storage and clock) with node:test coverage.
- Playwright: port from `PW_PORT` (default 4173), never reuses an existing server.
- CSS block wrapped in `@layer base` (utilities can opt back in) and covers summary, select, link, menuitemcheckbox, menuitemradio, combobox.
- AGENTS.md: "additions and changes amend it"; a TestFlight or Play internal-testing build counts as shipping.
- The app-mode spec takes `v` from BRIDGE_API_LEVEL.
- PR mobile note must add: theme, language and logout live only in the web sidebar, so app mode has none until the native shells provide them; the iOS overscroll risk above.
