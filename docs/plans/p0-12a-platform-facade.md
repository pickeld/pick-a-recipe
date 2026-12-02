# P0-12 PR 1 — Facade, bridge contract, and call sites

**Approach.** Put capability checks and browser fallbacks in `ui/frontend/src/lib/platform.ts`. Native branches use `isNativeApp() && supportsComponent(name)` and the existing `send()` (lib/native/bridge.ts ~:157). Require a matching `{ok:true}` reply before claiming an operation succeeded. Fall back only for a missing capability, `NoNativeBridgeError`, or the existing 5 s timeout; surface negative or malformed replies as failures. Native acknowledges presenting a sheet or accepting a download promptly, not after the user finishes. No `send` changes. Keep hardware and DOM probes out of module initialization so Node can import the facade. Use relative `.ts` imports in files reached by node tests (not `@/`).

```ts
type ShareInput = { url: string; title?: string; text?: string }
type DownloadInput =
  | { bytes: Uint8Array; base64?: never; url?: never; filename: string; mimeType: string }
  | { base64: string; bytes?: never; url?: never; filename: string; mimeType: string }
  | { url: string; bytes?: never; base64?: never; filename?: never; mimeType?: never }
type HapticStyle = 'light' | 'medium' | 'heavy' | 'success' | 'warning' | 'error' | 'selection'

interface PlatformV1 {
  clipboard: { write(text: string): Promise<void> }          // rejects when nothing was copied
  share(input: ShareInput): Promise<'opened' | 'copied'>       // app: native sheet; browser: copy (no navigator.share)
  openExternal(url: string): Promise<void>                     // http(s) only
  download(input: DownloadInput): Promise<void>
  haptic: { play(style: HapticStyle): Promise<boolean> }       // web: navigator.vibrate pattern per style; false if unavailable
  push: {
    isSupported(): boolean
    permissionState(): NotificationPermission | 'unsupported'
    currentSubscription(): Promise<PushSubscription | null | 'unsupported'>
    enable(): Promise<void | 'unsupported'>
    disable(): Promise<void | 'unsupported'>
  }                                                            // app mode → 'unsupported' until P2-8; browser delegates to lib/push.ts
  isVisible(): boolean
}
export function subscribePageVisibility(listener: () => void): () => void
export function usePageVisible(): boolean   // useSyncExternalStore over visibilitychange (put the hook where React import is fine)
```

Merge these entries into `components` in contracts/bridge-contract.json (api_level stays 1; SHIPPED_API_LEVEL = 0 so no bump):

```json
{
  "clipboard": { "events": {
    "write": { "type": "object", "properties": { "text": { "type": "string" } }, "required": ["text"] }
  }},
  "share": { "events": {
    "open": { "type": "object", "properties": { "url": { "type": "string" }, "title": { "type": "string" }, "text": { "type": "string" } }, "required": ["url"] }
  }},
  "browser": { "events": {
    "open": { "type": "object", "properties": { "url": { "type": "string" } }, "required": ["url"] }
  }},
  "download": { "events": {
    "save": { "type": "object", "properties": { "base64": { "type": "string" }, "url": { "type": "string" }, "filename": { "type": "string" }, "mimeType": { "type": "string" } } }
  }},
  "haptic": { "events": {
    "play": { "type": "object", "properties": { "style": { "type": "string", "enum": ["light", "medium", "heavy", "success", "warning", "error", "selection"] } }, "required": ["style"] }
  }},
  "toast": { "events": {
    "show": { "type": "object", "properties": { "message": { "type": "string" }, "kind": { "type": "string", "enum": ["error", "info", "success"] }, "key": { "type": "string" } }, "required": ["message", "kind", "key"] }
  }}
}
```
(gen-bridge supports only type/properties/required/enum/items; exactly-one-of base64|url is enforced in the facade and later in native.)

**Call sites.**
| Current call site | Change |
|---|---|
| recipe-page.tsx ~:243-249 share; :305 export link; :306 print | Create the share link once, resolve against the current origin, invalidate once the server creates it even if sharing fails, then `platform.share({url, title: recipe.name})`. Show `share.copied` only for `'copied'`; on failure show `share.copyFailed` and keep the minted link available for manual copy/retry. `:305` → `platform.download({url: kitchen.exportUrl(recipe.id)})`. Hide print in app mode. |
| planner-page.tsx ~:138-142 ICS | `platform.share({url})` in app mode, `platform.clipboard.write(url)` in the browser. Keep the selectable field and the browser's Copy label; Share label in app mode. Toast "Copied" only after a confirmed copy. |
| settings-page.tsx ~:174-190 export; library-page.tsx ~:183 export | Settings sends `TextEncoder` bytes, the existing dated filename, `application/json`. Library sends `kitchen.libraryExportUrl()`; keep the server's attachment filename. |
| External `_blank` links: recipe-page :408, shared-recipe-page :58, settings-page :280/:525, tasks-page :434, ai-providers-card :390, ai-tasks-card :181 | Shared `ExternalLink(props: ComponentProps<'a'>)` component: ordinary anchors in the browser and for modified clicks; plain app-mode clicks → `platform.openExternal`. Reuse `isPlainClick` (lib/native/navigation.ts ~:95). |
| notifications-card.tsx ~:30 | Keep hidden in app mode; browser callers go through `platform.push` (delegates to lib/push.ts). No native push before P2-8. |

Clipboard: try `navigator.clipboard.writeText` when available; on HTTP or permission failure use a temporary textarea + `document.execCommand('copy')`, restoring focus and selection in `finally`; place the textarea inside the active dialog when needed so a focus trap doesn't steal focus. `false` or an exception is a failure — never a success toast. External opens: http(s) only; without native, `window.open(url, '_blank', 'noopener')`; report a blocked popup instead of navigating the signed-in WebView. Downloads: native gets a same-origin `url` (validate exact scheme/host/port, no credentials) or base64 bytes, never `blob:`; browser URL fallback = attachment anchor; browser bytes fallback = Blob + object URL revoked after click. If native inline saving is unavailable and there's no working byte fallback, show a localized error. Never log settings backups or ICS URLs.

New strings in en.ts AND he.ts: at least `share.copyFailed`, a Share label for the planner in app mode, `common.exportFailed` (if you move settings' English-only export error), a popup-blocked error, a download-failed error.

**Tests.** Target 500–590 changed lines excluding generated types. Node tests (add every new test file to ui/frontend/tsconfig.test.json include): browser vs native dispatch, missing capability, 5 s timeout fallback (mock.timers), clipboard writeText success/failure and execCommand true/false, URL origin validation and inline payload exclusivity, haptic style mapping, push 'unsupported' in app mode with no push activity. Playwright: planner clipboard on a non-secure origin — `http://lan.test:<PW_PORT>` via `launchOptions.args: ['--host-resolver-rules=MAP lan.test 127.0.0.1']` plus the Vite preview host allowlist; assert `isSecureContext === false`, no async Clipboard API, expected text selected during execCommand, and the failure toast when execCommand returns false. App-mode smoke: matching native reply → no false copy toast.

**PR note (for the PR body later):** neither shell ships yet; future shells implement the six components, truthful acknowledgements, an external `_blank` safety net, same-origin downloads with the WebView cookie jar, and base64 saving. Label `mobile-impact:none`.

## Changes from the plan

- **Size.** About 814 changed lines excluding `bridge-types.ts` and this file, over the 500–590 target and the ~600 AGENTS.md limit. Most of it is `platform.ts` (~237) and `platform.test.ts` (~280). If it must shrink, the push facade, visibility helpers and `usePageVisible` (no callers until PR 3) are the cleanest piece to move out.
- **Blocked popups.** `openExternal` falls back to `window.open(url, '_blank')` and then sets `opener = null`, not `window.open(url, '_blank', 'noopener')`: with `noopener` the call always returns `null`, so a blocked popup cannot be told apart from an opened one.
- **Push wiring.** `lib/push.ts` reaches `api.ts`, which uses `@/` imports that Node tests cannot load or type-check, so `platform.ts` cannot import it. `main.tsx` hands it in with `provideWebPush(webPush)`; without it, `platform.push` reports unsupported.
- **Errors.** Added `PlatformError` with a `code` (`rejected`, `invalidUrl`, `copyFailed`, `popupBlocked`, `downloadFailed`) so call sites can pick a message. Malformed `download` input (not exactly one source, missing filename or type, filename on a URL download) throws `TypeError`. `share` also accepts only http(s) URLs.
- **Strings.** Keys are `share.copyFailed`, `common.share`, `common.exportFailed`, `platform.popupBlocked`, `platform.downloadFailed`, plus `platform.openFailed` for a refused native open. The settings page stays English-only apart from the export failure; a server error still shows the server's message.
- **Recipe share retry.** The minted link lives in a ref, cleared on recipe change and on revoke. The failure toast shows it and offers a Copy action that retries with the same link.
- **Print.** Also hidden in app mode on the shared recipe page, not only the recipe page.
- **Hook location.** `usePageVisible` is in `src/hooks/use-page-visible.ts`.
- **Haptics.** `platform.haptic` has no call sites yet; `timer-store.ts` keeps `navigator.vibrate` until PR 2.
- **Test fixtures.** `gen-bridge.test.ts` used `toast` as its example of an event-less component; it now uses `badges`. Playwright gained a `/api/kitchen/plan` fixture and an `openIcsFeed` helper; `vite.config.ts` allows the `lan.test` preview host.
- **Playwright install.** `npx playwright install --with-deps` needs root, which this sandbox lacks; `--only-shell chromium` without system dependencies worked and the suite ran.

### After review

The bullets above describe the first draft (03d91bc). Review asked for a smaller PR and six fixes; this section is what the branch now does.

- **Split.** PR 1 (`feat/p0-12a1-platform-facade`) keeps clipboard, share and download: contract components `clipboard.write`, `share.open` and `download.save`; recipe share and export, planner ICS, settings export and library export; print hidden in app mode on both recipe pages. `ExternalLink`, the `browser.open` component and `platform.openExternal` move to a stacked PR (`feat/p0-12a2-external-links`, plan in `p0-12a2-external-links.md`). The push facade, `isVisible`/`subscribePageVisibility`/`usePageVisible`, `haptic`, and the `haptic.play` and `toast.show` entries are gone; they come back with their first callers in PR 2 and PR 3. The PR note's six components become three here. `notifications-card.tsx`, `main.tsx` and `gen-bridge.test.ts` are unchanged from main (`toast` has no events again).
- **Size.** About 640 changed lines excluding `bridge-types.ts` and this file.
- **Errors.** Codes are `invalidUrl`, `copyFailed`, `shareFailed` and `downloadFailed`. A refused or broken native reply raises the code of that capability, so a refused share sheet is `shareFailed`, not a copy failure.
- **Recipe share.** No cached link: RecipePage is not keyed per recipe and SousChef moves from recipe to recipe, so a cached link could belong to the previous recipe or a revoked token. Every "Copy share link" mints a link. The failure toast keeps the exact URL it shows, and its Copy action copies that URL with `platform.clipboard.write`, with its own success and failure toasts; it never shares or mints again.
- **Refused native share.** New `share.failed` string (en and he), used on the recipe page and the planner. The planner's failure toast offers Copy, which only copies.
- **Tests.** The fake `closest()` honors its selector, and the execCommand stub records the textarea's parent, which must be the dialog. App-mode Playwright installs a fake clock, checks `window.__par.receive` exists, checks no toast before advancing, runs 6 s past the 5 s reply timeout, and asserts no `clipboard/write` and no "Copied"; a control case without a reply does see `clipboard/write`. A `lan.test` case shares recipe A with execCommand failing ("Could not copy", no "Share link copied"), moves to recipe B, copies A's link from the old toast without a new mint, then mints and copies B's own link.
- **AGENTS.md.** Bridge rules add that native replies within 5 s and acknowledges before any picker or permission prompt.

### Rebase onto P0-11b

- Rebased onto P0-11b PR 3 (lint ban). Share URLs use a new `absoluteUrl()` in
  lib/platform.ts instead of `window.location.origin`, so recipe-page needs no
  lint disable; the TODO(P0-12) navigator override drops planner-page and
  recipe-page (no bare `navigator` left there). The library export button sits
  next to PR 1's `AppLink`.
