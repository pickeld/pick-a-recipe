# Agent rules for Pick-a-Recipe

## What this repo is

Pick-a-Recipe turns cooking videos and web pages into structured recipes. A
Flask backend (`ui/app.py` and the Python modules at the root) serves the API,
auth and Socket.IO events. A React PWA in `ui/frontend` is the main client.
Native iOS (Swift) and Android (Kotlin) apps are planned: they wrap the PWA,
show every web route as a native screen, and follow a path configuration the
server delivers from `contracts/`.

## Parity

Every web or backend change must reach both apps: iOS in `mobile/ios` and
Android in `mobile/android` (Kotlin). Server-delivered changes need no native source churn when both apps already
support them. A change with no effect on either app says so in the PR, with
the reason.

Since 2026-12-03 iOS (`mobile/ios`) runs as a parallel track. Android has
priority, so when both can't ship at once, Android goes first and the iOS
follow-up is tracked on the Mobile apps board. The parity rule still applies:
a change that reaches only one app says in its PR which card tracks the other.

Adding a web route to `ui/frontend/src/App.tsx` means adding a rule to
`contracts/parity.yaml`. `tests/test_parity_contract.py` enforces it in both
directions, and fails on routes declared outside `App.tsx` or through router
APIs it cannot read (`useRoutes`, `createBrowserRouter`, namespace imports).
Outside `App.tsx` a comment that mentions `<Route` fails too, since JSX may
render it; write `Route` without `<`. Test files (`*.test.*`, `*.spec.*`) are
not scanned. Routes may nest: a relative `path` joins its nearest ancestor's,
an index route takes that ancestor's path (one index route per path), a
trailing slash is dropped, and a path may repeat across `Routes` blocks (the
background-location modal pattern) but not within one. Every path in a later
`Routes` block must also be in the first, and `path="*"` is accepted only at
the top level.
The scanner's docstring (`extract_route_patterns`) lists the accepted shapes.
The rules themselves live in `ui/app_contract.py`.

The server compiles `parity.yaml` into the path configuration it serves at
`GET /api/app/path-config?bridge=<N>`. After changing `parity.yaml` or the
compiler in `ui/app_contract.py`, run `python scripts/export_path_config.py`
from the repository root and commit `contracts/generated/path-config.json`
and any app copies it updates (the bundled offline fallback in
`mobile/android` and `mobile/ios`). Each copy is compiled at the level
its app pins in `<app root>/.bridge-level`, as `?bridge=<N>` would serve it;
the exporter fails when the pin is missing. The Server tests job fails when a
copy is stale; `--check` reports the same without writing. Native readers get
`settings.bridge` and `settings.schema` as JSON numbers (Gson reads them as
doubles on Android), so compare them numerically. A `parity.yaml` that fails
to load does not stop the server: it logs the error, and the handshake and
path-config answer 503 `{"error": "app contract unavailable"}`.

## Mobile impact

Review both apps when a change touches any of these, including the server code
that implements them:

- `contracts/**`, except `contracts/parity.yaml` and the generated
 `contracts/generated/path-config.json`
- `ui/app_contract.py` (the contract validation rules)
- `ui/frontend/src/lib/native/**`
- `ui/frontend/src/lib/platform.ts`
- `ui/mobile_auth.py`, `ui/app_login_codes.py`
- `ui/push.py` (push notification payloads)
- in `ui/app.py`: the `/api/mobile/*`, `/api/app/*` and `/auth/app-session`
 routes, `_mobile*` functions, and the helpers in `APP_FACING_HELPERS` in
 `scripts/mobile_impact.py`

The `Mobile impact` check requires triggered PRs to touch both `mobile/ios/`
and `mobile/android/`, or carry `mobile-impact:none` or
`mobile-impact:server-only`. Explain the impact on both apps in the PR. Labels never bypass the bridge version check. The
check runs main's copy of `scripts/mobile_impact.py`, so a change to the gate
takes effect after it merges.

## Compatibility

`contracts/bridge-contract.json` carries the bridge `api_level`, a capability
level. While a bridge level is open, its contract can change without a bump.
Once the base level has shipped, any bridge contract change requires exactly
`+1`. The level never decreases or advances by more than one per PR. Anything
that needs a new capability (a `parity.yaml` rule, a web feature) is gated on
its level with `since`. The test fails if a rule's `since` is above
`api_level`. A bridge component or root event added after level 1 carries
`since` in `contracts/bridge-contract.json` (a root event's sits next to its
payload schema); the web uses it only when the app's UA `bridge <N>` reaches
that level, and keeps its own UI otherwise. An app's
`.bridge-level` pin is raised in the same PR that ships its handlers for the
newer level (for Android, the P2-2 handlers).

`SHIPPED_API_LEVEL` in `scripts/mobile_impact.py` tracks the highest level
spoken by a released native build: 3 since the Android push handlers (#280),
in every Release APK and Play build since 2026-12-03 23:06 UTC. A TestFlight or
Play internal-testing build counts as a release.

Releases go out on most merges to main, so count support in time, not
releases. The server keeps serving an older level until the first app build
that speaks the newer one has been live in both stores for 90 days and the
handshake's minimum app build has been raised past the old builds. The apps
keep speaking every level down to the minimum of the oldest server they
support.

No app supports a server older than the first release that contains
`GET /api/app/handshake`; the apps raise their oldest supported server under
the same time rule. The apps call the handshake first and show a native
screen instead of loading the web app when:

- it answers 404 (any body): the server is too old;
- its `bridge_api.max` is below the lowest level the app speaks: the server
  is too old;
- the app's own build is below `min_app_build[<platform>]`: the app must be
  updated.

The handshake reports the bridge range (`api_level` and
`contracts/app-compat.json`), the minimum app build per platform, and a
`path_config_version` that changes whenever the compiled path configuration
of any served level does (not for comment-only edits to
`contracts/parity.yaml`). It stays
unauthenticated and works before first-run setup. Its shape is
`contracts/fixtures/handshake.v1.json`. Adding a key is not a breaking
change: the apps ignore keys they don't know (Kotlin `ignoreUnknownKeys =
true`, Swift `Decodable` with optional new fields). Removing or renaming a key,
or changing its type or meaning, is breaking and bumps `schema`; an app that
sees a `schema` it doesn't know treats the server as incompatible and says so.

Root bridge events use the reserved `app` component on the wire; do not add
`app` to the contract's `components` map. After editing the bridge contract,
run `node scripts/gen-bridge.mjs` from the repository root and commit
`ui/frontend/src/lib/native/bridge-types.ts`.

Bridge wire rules, the same for both shells:

- The app appends `PickARecipeApp/<build> (<ios|android>; bridge <N>)` to the
  stock user agent: platform in lowercase, one space before `(`. `<build>` is
  the integer build code (Android versionCode, iOS CFBundleVersion), never the
  release tag.
- Every message is `{id, component, event, data}`, with `data.metadata.{url,v}`.
  `v` is the page's bridge level; native must not reject a message whose `v`
  is higher than its own. Ids are opaque strings. A reply echoes the request's `id`, `component` and
  `event`.
- Native calls `window.__par.receive(json|object)` with replies and
  `window.__par.emit(name, object)` with app events, never before the page has
  loaded (`didFinish` / `onPageFinished`; later, the first `visitRendered`).
  The wait is for unsolicited emits only: a reply may go out as soon as its
  request arrives, since `main.tsx` installs `__par` before anything can send.
- Accept messages only from the main frame of the allowed origin, matching
  scheme, host and port exactly. Android uses
  `WebViewCompat.addWebMessageListener`, never `addJavascriptInterface`; iOS
  checks `frameInfo.isMainFrame` and `securityOrigin`. UA detection is not
  authentication.
- `send()` takes exactly one reply and times out after 5 s, or after the
  call's own `timeoutMs`. `alert.confirm`, `menu.show` and `select.show`
  reply with the user's choice and wait 10 minutes; after that the page
  treats the dialog as dismissed and drops a late reply. `push.enable` and
  `push.disable` wait 2 minutes. `voice.speak` waits min(3 min, 5 s + 120 ms
  per character of `text`); `voice.listen` waits `maxMs` + 2 minutes.
  Multi-reply components come later.
- Native replies within 5 s and acknowledges before any picker or permission
  prompt. `alert.confirm`, `menu.show` and `select.show` are the exception:
  show the dialog at once over the WebView that asked, and reply when it
  closes, dismissal included. So are `push.enable` and `push.disable`
  (level 3): reply once the permission prompt, the push service and the
  server are done, with `{ok: true}` or `{ok: false, error: <code>}`.
  And so are `voice.speak` and `voice.listen` (level 4): reply once speech
  ends or recognition is done. `voice.listen` shows its rationale and the
  microphone permission prompt before it replies.
- `push.status` replies `{ok, supported, enabled, permission}`, permission
  one of `granted`, `denied`, `default`. Error codes the web translates:
  `permission_denied`, `push_unavailable` (no transport this server accepts),
  `network`, `failed`, and the `/api/push/subscribe` codes. `push.language`
  is fire-and-forget: the app calls `POST /api/push/language` for its own
  endpoint.
- `voice` (level 4) is thin: native speaks, listens and stops; the web owns
  the commands, the state machine and the UI, and native never interprets
  recipe content. `lang` is `en` or `he`.
  - `voice.status` replies `{ok, speak, listen, permission, listenReason,
    modelDownload}`. `speak`: an
    on-device TTS voice (no network needed) exists for `lang`. `listen`:
    on-device recognition exists for `lang` (Android: API 31+,
    `SpeechRecognizer.isOnDeviceRecognitionAvailable`, and
    `createOnDeviceSpeechRecognizer` accepts the language); where that can't
    be checked cheaply, `listen` is true and the first listen replies
    `unavailable`. `permission` is `granted`, `denied` (the user chose "don't
    ask again", or denied twice) or `default`. `listenReason` says why
    `listen` is false: `no_model` (on-device recognition exists but the
    language's model isn't installed; Android API 33+
    `checkRecognitionSupport`), `unsupported` (no on-device recognition, API
    below 31 or no engine), `permission` (denied for good), or `ok`.
    `modelDownload` is true when `voice.downloadModel` can start a download
    for `lang` (Android API 33+ `triggerModelDownload`).
  - `voice.downloadModel` takes `{lang}` and replies `{ok: true}` once the
    system download UI or request has started, within 5 s.
    `voice.openSettings` is fire-and-forget and opens the app's system
    settings page, for a microphone permission denied for good.
  - `voice.speak` takes `{text, lang}`, `text` at most 4000 characters, and
    replies `{ok: true, interrupted}` once speech ends.
  - `voice.listen` takes `{lang, maxMs}`, `maxMs` from 1000 to 15000, and
    replies `{ok: true, transcript, alternatives: [string]}`.
  - `voice.stop` is fire-and-forget: it stops speech and listening, and a
    pending speak replies `{ok: true, interrupted: true}`, a pending listen
    `{ok: false, error: "stopped"}`.
  - One speech and one listen at a time, never both at once. A new speak
    cuts the previous one, which replies `{ok: true, interrupted: true}`. A
    listen stops speech first, and a speak ends a running listen, which
    replies `{ok: false, error: "stopped"}`. A listen while another runs
    replies `busy`. On Android 31-32, which can't check a language's model,
    the first listen may show the permission prompt before it replies
    `unavailable`; API 33+ reports `no_model` in `voice.status` instead.
  - Native stops both when the app goes to the background (the WebView's
    activity `onStop`), on `appResumed`, and on navigation away from the page.
  - Error codes (`{ok: false, error: <code>}`): `unavailable` (no on-device
    engine for the language), `permission_denied`, `no_match`, `timeout`
    (nothing heard in `maxMs`), `busy`, `stopped`, `failed`.
  - Privacy: audio never leaves the device and never reaches the page or the
    server. Recognition is on-device only, with no fallback to a network
    recognizer; TTS uses only voices that need no network connection. The
    page gets transcript text only, and never logs it or sends it to the
    server (no API calls, no analytics). The microphone permission is asked
    on the first listen, after a native rationale (en and he); without it
    read-aloud keeps working. Browsers get no voice mode: the Web Speech API
    often sends audio to a server.
- Each tab is its own WebView. An off-screen tab reports
  `document.visibilityState === 'hidden'` and fires `visibilitychange` when it
  changes. On foreground, emit `appResumed` to every loaded WebView.
- `toast.show` is fire-and-forget and arrives from every tab, twice from a
  WebView on a job page: show it once per `key` across WebViews, and keep a
  `kind: "error"` toast until the user dismisses it.

## WebView session

The WebView uses the ordinary cookie session; page JavaScript never sees a
JWT. Both shells follow the same contract:

- To sign the WebView in, `POST /api/mobile/web-session` with the Bearer
  token (response: `contracts/fixtures/web-session.v1.json`), then load
  `/auth/app-session?code=…&next=<path>` in the main frame yourself with the
  header `X-PAR-Handoff: 1` (Android `loadUrl(url, headers)`, iOS a
  `URLRequest` with the header set). A page can't add that header to a
  navigation, so the server refuses the code without it, and leaves it
  unspent. It also refuses a load the browser marks cross-site or same-site in
  `Sec-Fetch-Site`. Chromium sends that header only to HTTPS and localhost, so
  on a plain-HTTP server the app header is the only check. A code is single
  use and lives 60 s. A family holds at most 5 unspent codes; past that the
  mint answers 429 with `Retry-After`: wait that long and retry silently.
- Add `X-PAR-Handoff` only to a URL the app just built from a code it minted
  itself. Never add it in navigation interception, reload or a generic "our
  origin" helper: a link to `/auth/app-session?code=<someone else's code>`
  would then sign the user into that account. Load only codes the app minted
  itself, and never route an app link or universal link for `/auth/*` into the
  WebView.
- Both platforms drop the header on redirects. Load the server's final origin
  (scheme, host, port) directly; a server behind an HTTP-to-HTTPS redirect
  refuses every handoff.
- The cookie lives only as long as the app's refresh family, and the role
  always comes from the account. On a main-frame navigation to `/login` or the
  bridge event `auth.expired` (posted by the web app in app mode), mint a new
  code natively and silently load `/auth/app-session?code=…&next=<last content
  path>`, at most once per 30 s, before showing native sign-in.
- Intercept a main-frame navigation to `/logout` as native sign-out:
  `POST /api/mobile/auth/logout`, then show native sign-in.
- The server redacts the code from its own access log. Redact the query
  string of `/auth/app-session` in any proxy log in front of it.
- With `SESSION_COOKIE_SECURE` on, a server reached over plain HTTP never gets
  the cookie back, so the handoff fails; the 30 s rule bounds the retries.

## Management page

The operator of the paid cloud has a management console at `pick-a-recipe.com/_manage` (a separate
service; source in the private repo `pickeld/pick-a-recipe-cloud`, folder `admin/`). It is read-only
and sees a sanitized snapshot, never the live databases.

Every new feature, in this repo or the cloud one, is discussed with the owner before the PR opens:
should the management page show it? That means a metric, a per-user field, a chart, an alert, or a
control (disable, grant, delete). The PR description says the outcome in one line, either
"Management page: not needed, because ..." or "Management page: shows X, tracked in <PR or card>".

When the answer is yes, decide with the owner:

- what is added to the snapshot (`par_cloud/export.py` in the cloud repo), which carries counts,
  dates, sources and sites only, never keys, tokens, passwords, push data, recipe contents, titles or
  full links;
- whether the data exists today or needs a new event (for example cost per import);
- for a control: it goes through a narrow internal API in `par_cloud` and is written to the audit
  log, never by editing customer data from the console.

A feature that only affects a self-hosted install has no cloud page to show: say so in one line.

## Localization

Every new user-visible string, web or native, ships in English and Hebrew.
`ui/frontend/src/locales/he.ts` is not type-checked against `en.ts`, so add the
key to both files.

## PR size

About 600 changed lines or fewer, excluding generated code. Split larger work.

## Open source and the paid cloud

This repo is the open-source app; the paid cloud is a private repo (`pickeld/pick-a-recipe-cloud`)
that builds on it through generic extension seams (`ui/extensions.py`, `tenancy.py`; see
[docs/cloud.md](docs/cloud.md)). Never add billing, ads, cloud secrets or product names to this repo.
A change to a seam, a hook payload, `/api/auth/status` or the job pipeline hooks must keep the private
repo's tests green: run `PAR_PUBLIC_REPO=<this checkout> python -m pytest tests admin/server/tests`
there, and say in the PR that you did. If the cloud needs something this repo lacks, add a generic seam
here rather than forking. Self-hosted behaviour must not change when no extension is loaded.

## Where things are documented

- Server setup: [README.md](README.md) ("Manual Installation")
- Frontend development: [ui/README.md](ui/README.md) ("Frontend development")
- Frontend conventions: [ui/frontend/FRONTEND_SPEC.md](ui/frontend/FRONTEND_SPEC.md)
- Android app: [mobile/android/README.md](mobile/android/README.md)
- Release versions (vYY.MM.DD, then -2, -3 for later releases the same UTC
  day) and commit prefixes:
  [.github/workflows/release.yml](.github/workflows/release.yml)

Server tests:

```bash
pip install -r requirements-dev.txt && python -m pytest tests/ -q
```

Frontend checks:

```bash
cd ui/frontend && npm ci && npm run build && npm run lint && npm test
```
