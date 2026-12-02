# P0-12 PR 2a — Cook wake lock, haptic

First half of P0-12 PR 2, split from the timers work after review; `p0-12b2-timers.md` stacks on it.

`platform.ts` gains:

```ts
wakeLock: { isSupported(): boolean; acquire(onRelease?: () => void): Promise<() => Promise<void>> }
haptic: { play(style: 'light'|'medium'|'heavy'|'success'|'warning'|'error'|'selection'): Promise<boolean> }
export function isPageVisible(): boolean
```

Contract additions (components; api_level stays 1, not yet shipped):

```json
{
  "wakeLock": { "events": {
    "set": { "type": "object", "properties": { "enabled": { "type": "boolean" }, "leaseId": { "type": "string" } }, "required": ["enabled", "leaseId"] }
  }},
  "haptic": { "events": {
    "play": { "type": "object", "properties": { "style": { "type": "string", "enum": ["light", "medium", "heavy", "success", "warning", "error", "selection"] } }, "required": ["style"] }
  }}
}
```

- **Wake lock.** In the app with the `wakeLock` component, `acquire` sends `wakeLock.set {enabled: true, leaseId}` and resolves on `{ok: true}`; this works on plain HTTP. Anything else (a refusal, a malformed reply, a timeout, a failed post) rejects with `PlatformError('wakeLockFailed')` and sends a best-effort `{enabled: false}` for that lease, in case the app holds it anyway. Release uses `send`, ignores failures and runs once. Outside the app, `navigator.wakeLock` if present; `onRelease` reports a browser sentinel the system drops. `wakeLockFailed` has no user string: cook mode shows the toggle inactive.
- **Cook mode** (`pages/cook-mode-page.tsx`, `useWakeLock`): acquires while visible and wanted, releases on toggle off, hide and unmount, and shows active only after the grant. An acquire that resolves after a drop releases its own lease, not a newer one.
- **Haptic.** With the `haptic` component, `play` posts `haptic.play {style}` and never waits. Otherwise `navigator.vibrate`: light 10, medium 20, heavy 40, selection 5, success `[20, 60, 20]`, warning `[300, 150, 300]` (today's timer beep), error `[60, 40, 60, 40, 60]`. `beep()` in `timer-store.ts` plays `warning`.
- **Lint.** `timer-store.ts` and `cook-mode-page.tsx` leave the TODO(P0-12) `navigator` override; only `src/lib/push.ts` stays. FRONTEND_SPEC.md says so.
- **Startup replies.** Cook mode sends `wakeLock.set` as it mounts, which can be before the shell's page-load callback. AGENTS.md now says a reply may go out as soon as its request arrives (`main.tsx` installs `__par` first); only unsolicited emits wait for page load.
- **Playwright.** The fake shell in `e2e/fixtures.ts` answers requests from a `nativeReplies` option (default: grant `wakeLock.set`), so cook tests leave no 5 s pending acquire. The wake-lock test opts out to grant by hand: inactive until the grant, release on hide, a new lease on return, release when the app navigates away.

Native requirements (PR body):

- Declare the components the shell supports in `data-bridge-components` on `<html>` at document start.
- `wakeLock.set {enabled: true}` replies `{ok: true}` once the screen is held, `{ok: false}` on refusal. Leases are keyed by (WebView, `leaseId`); the screen stays on while any lease is held. `{enabled: false}` releases that lease, is idempotent and replies `{ok: true}`; an unknown lease is a no-op. Drop a WebView's leases when its screen is destroyed or backgrounded. Handle `set` messages in arrival order.
- `haptic.play {style}` is fire-and-forget: no reply.
- Reply to a request as soon as it arrives, even before the page-load callback.
