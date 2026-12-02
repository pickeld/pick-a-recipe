# P0-12 PR 2b — Timer backends

Second half of P0-12 PR 2, stacked on `feat/p0-12b1-wakelock-haptic` (`p0-12b1-wakelock-haptic.md`).

Timer state moves behind `ui/frontend/src/lib/timer-backend.ts`; `timer-store.ts` stays the React adapter. Each document picks one backend on first use: native when `isNativeApp() && supportsComponent('timers')`, else the web clock. Once native owns timers the web never switches to its own clock or replays a command after a transport failure, which would ring twice.

```ts
export interface TimerBackend {
  readonly ownsAlerts: boolean
  start(seconds: number, label: string, recipe?: string): string
  togglePause(id: string): void
  addTime(id: string, seconds: number): void
  remove(id: string): void
  getSnapshot(): readonly KitchenTimer[]
  subscribe(listener: () => void, onDone?: (timer: KitchenTimer) => void, onError?: (error: TimerError) => void): () => void
}
export function timerBackend(): TimerBackend      // chosen once per document
export function createTimerBackend(): TimerBackend
export function setTimerBackend(backend: TimerBackend | null): void   // node tests
export function parseTimerSnapshot(data: unknown): { timers: KitchenTimer[]; revision: number } | null
```

Contract additions (api_level stays 1, not yet shipped): component `timers` with `start {id, seconds, label, recipe}`, `toggle {id}`, `add {id, seconds}`, `remove {id}` and `list {}`; root event `timersChanged {revision, timers: [{id, label, recipe, endsAt, duration, pausedLeft?, done}]}`. The `list` reply has the same shape. `endsAt` is epoch ms, `pausedLeft` ms, `duration` and command `seconds` seconds.

- **Web backend.** Today's transitions, including Add Time restarting a done timer. `onDone` fires once per timer that finishes on its clock.
- **Native backend.** Commands `post`; a failed post throws `TimerError('commandFailed')`. It subscribes to `timersChanged` before sending `list`, validates both, and applies a snapshot only if its `revision` is newer than the last applied, so a list reply that arrives after a broadcast is dropped only when older. A failed, timed-out or malformed first `list` or a malformed broadcast reports `syncFailed`; a list failure after a valid broadcast stays quiet. A `start` whose id no snapshot carries within 3 s reports `commandFailed` once and is never retried. No optimistic state: a timer shows only once a snapshot carries it. The display clock moves countdowns while visible but never marks a timer done: the app raises its own alarms (`ownsAlerts`).
- **Snapshots.** A whole snapshot is rejected, keeping the previous one, if a timer is malformed (non-finite numbers, negative `duration` or `pausedLeft`), an id repeats, or `revision` is missing. `pausedLeft: null` counts as omitted (kotlinx.serialization writes null for an unset `Long?`); a done timer's `pausedLeft` maps to `null`.
- **Alerts.** `<TimerAlerts/>`, mounted once next to `<Toaster/>` in `App.tsx`, owns completion and failure alerts; `TimerTray` only renders and runs commands. On a web-owned completion it beeps, then shows a system notification only while hidden with permission granted, and toasts unless the notification was really shown (Android Chrome throws "Illegal constructor" even with permission; a WebView has no `Notification`). Failures toast `timers.failed` ("Could not update your timers.") or `timers.syncFailed` ("Could not load your timers."), en and he.
- **Tests.** Node: selection, web transitions, native envelopes, revisions, `pausedLeft: null`, duplicate ids, the 3 s start check, the display clock. Playwright app mode: a snapshot moves the countdown with no web alert; an unanswered `list` toasts after 5 s (opts out of the fixture's `timers.list` answer, which now returns `{timers: [], revision: 0}`). Playwright browser: a completion while hidden notifies, or toasts when the constructor throws.

Native requirements (PR body):

- Declare `timers` in `data-bridge-components` on `<html>` at document start.
- The app owns timer persistence and alarms. Web ids are opaque strings; ignore a `start` whose id already exists, and treat a command for an unknown id as a no-op. `add` on a done timer restarts it for that many seconds; on a paused one it adds to `pausedLeft`.
- After every change, emit the full ordered `timersChanged` to every loaded WebView, with a `revision` that only grows while any page is loaded. Reply to `list` with the same shape and current revision, as soon as the request arrives.
- Units: `endsAt` epoch ms, `pausedLeft` ms, `duration` and `seconds` in seconds. Omit `pausedLeft` (or send null) while running or done.
