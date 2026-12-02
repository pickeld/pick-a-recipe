/**
 * Kitchen timers behind one backend per document: the web clock, or the native app once it owns them.
 * A native backend never falls back to the web clock and never replays a command, so an alarm cannot fire twice.
 */
import { isNativeApp } from './native/app-mode.ts'
import { on, post, reportListenerError, send, supportsComponent } from './native/bridge.ts'
import { isPageVisible } from './platform.ts'

export interface KitchenTimer {
  id: string
  label: string
  recipe: string
  /** Epoch ms. */
  endsAt: number
  /** Seconds. */
  duration: number
  /** Ms left while paused; null while running or done. */
  pausedLeft: number | null
  done: boolean
}

export type TimerErrorCode = 'commandFailed' | 'syncFailed'

export class TimerError extends Error {
  name = 'TimerError'
  readonly code: TimerErrorCode

  constructor(code: TimerErrorCode, options?: ErrorOptions) {
    super(code, options)
    this.code = code
  }
}

export interface TimerBackend {
  /** The app raises its own alarms: the web must not alert for these timers. */
  readonly ownsAlerts: boolean
  /** Throws TimerError('commandFailed') when the command cannot reach the owner. */
  start(seconds: number, label: string, recipe?: string): string
  togglePause(id: string): void
  addTime(id: string, seconds: number): void
  remove(id: string): void
  getSnapshot(): readonly KitchenTimer[]
  /** `listener` runs on every change and display tick; `onDone` once per timer that finishes on this backend's clock. */
  subscribe(listener: () => void, onDone?: (timer: KitchenTimer) => void, onError?: (error: TimerError) => void): () => void
}

const TICK_MS = 500
const isRunning = (t: KitchenTimer) => !t.done && t.pausedLeft === null

type Subscriber = { listener: () => void; onDone?: (timer: KitchenTimer) => void; onError?: (error: TimerError) => void }

function subscribers() {
  const all = new Set<Subscriber>()
  const each = (call: (s: Subscriber) => void) => {
    for (const s of [...all]) {
      try {
        call(s)
      } catch (error) {
        reportListenerError(error)
      }
    }
  }
  return {
    add(s: Subscriber) {
      all.add(s)
      return () => void all.delete(s)
    },
    changed: () => each((s) => s.listener()),
    done: (timer: KitchenTimer) => each((s) => s.onDone?.(timer)),
    failed: (error: TimerError) => each((s) => s.onError?.(error)),
  }
}

function ticker(onTick: () => void) {
  let interval: ReturnType<typeof setInterval> | null = null
  return (running: boolean) => {
    if (running && !interval) interval = setInterval(onTick, TICK_MS)
    else if (!running && interval) {
      clearInterval(interval)
      interval = null
    }
  }
}

function createWebBackend(): TimerBackend {
  let timers: readonly KitchenTimer[] = []
  const subs = subscribers()
  const run = ticker(tick)

  function tick() {
    const now = Date.now()
    const finished: KitchenTimer[] = []
    const next = timers.map((t) => {
      if (!isRunning(t) || t.endsAt > now) return t
      const done = { ...t, done: true }
      finished.push(done)
      return done
    })
    if (finished.length) timers = next
    run(timers.some(isRunning))
    subs.changed()
    for (const timer of finished) subs.done(timer)
  }

  function update(change: (t: KitchenTimer) => KitchenTimer | null) {
    timers = timers.flatMap((t) => change(t) ?? [])
    run(timers.some(isRunning))
    subs.changed()
  }

  return {
    ownsAlerts: false,
    start(seconds, label, recipe = '') {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
      timers = [...timers, { id, label, recipe, endsAt: Date.now() + seconds * 1000, duration: seconds, pausedLeft: null, done: false }]
      run(true)
      subs.changed()
      return id
    },
    togglePause: (id) =>
      update((t) => {
        if (t.id !== id || t.done) return t
        if (t.pausedLeft === null) return { ...t, pausedLeft: Math.max(0, t.endsAt - Date.now()) }
        return { ...t, endsAt: Date.now() + t.pausedLeft, pausedLeft: null }
      }),
    addTime: (id, seconds) =>
      update((t) => {
        if (t.id !== id) return t
        if (t.done) return { ...t, done: false, endsAt: Date.now() + seconds * 1000, pausedLeft: null }
        if (t.pausedLeft !== null) return { ...t, pausedLeft: t.pausedLeft + seconds * 1000 }
        return { ...t, endsAt: t.endsAt + seconds * 1000 }
      }),
    remove: (id) => update((t) => (t.id === id ? null : t)),
    getSnapshot: () => timers,
    subscribe: (listener, onDone, onError) => subs.add({ listener, onDone, onError }),
  }
}

const isFiniteNumber = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)

function parseTimer(raw: unknown): KitchenTimer | null {
  if (typeof raw !== 'object' || raw === null) return null
  const { id, label, recipe, endsAt, duration, pausedLeft, done } = raw as Record<string, unknown>
  if (typeof id !== 'string' || typeof label !== 'string' || typeof recipe !== 'string' || typeof done !== 'boolean') return null
  if (!isFiniteNumber(endsAt) || !isFiniteNumber(duration) || duration < 0) return null
  // kotlinx.serialization writes null for an unset Long?, so null means omitted.
  if (pausedLeft != null && !(isFiniteNumber(pausedLeft) && pausedLeft >= 0)) return null
  return { id, label, recipe, endsAt, duration, pausedLeft: done || pausedLeft == null ? null : pausedLeft, done }
}

export type TimerSnapshot = { timers: KitchenTimer[]; revision: number }

/** A `timersChanged` payload or `timers.list` reply, or null when any part of it is malformed or repeats an id. */
export function parseTimerSnapshot(data: unknown): TimerSnapshot | null {
  if (typeof data !== 'object' || data === null) return null
  const { timers: list, revision } = data as { timers?: unknown; revision?: unknown }
  if (!Array.isArray(list) || !isFiniteNumber(revision)) return null
  const timers: KitchenTimer[] = []
  const ids = new Set<string>()
  for (const raw of list) {
    const timer = parseTimer(raw)
    if (!timer || ids.has(timer.id)) return null
    ids.add(timer.id)
    timers.push(timer)
  }
  return { timers, revision }
}

const START_CONFIRM_MS = 3000

function createNativeBackend(): TimerBackend {
  let timers: readonly KitchenTimer[] = []
  let connected = false
  // The revision of the last applied snapshot: an older or repeated one (a list reply after a broadcast) is ignored.
  let revision = -Infinity
  // Started here and not yet seen in a snapshot.
  const unconfirmed = new Map<string, ReturnType<typeof setTimeout>>()
  const subs = subscribers()
  // Only moves the countdowns: done and the alarm come from the app's next snapshot.
  const run = ticker(() => {
    if (isPageVisible()) subs.changed()
  })

  function apply(next: TimerSnapshot) {
    if (next.revision <= revision) return
    revision = next.revision
    timers = next.timers
    for (const timer of timers) {
      clearTimeout(unconfirmed.get(timer.id))
      unconfirmed.delete(timer.id)
    }
    run(timers.some(isRunning))
    subs.changed()
  }

  function connect() {
    if (connected) return
    connected = true
    // Subscribe first, so a change made while the list is in flight is not lost.
    on('timersChanged', (data) => {
      const next = parseTimerSnapshot(data)
      if (next) apply(next)
      else subs.failed(new TimerError('syncFailed'))
    })
    send('timers', 'list', {}).then(
      (reply) => {
        const next = parseTimerSnapshot(reply)
        if (next) apply(next)
        else if (revision === -Infinity) subs.failed(new TimerError('syncFailed'))
      },
      (error: unknown) => {
        if (revision === -Infinity) subs.failed(new TimerError('syncFailed', { cause: error }))
      },
    )
  }

  function command(...args: Parameters<typeof post>) {
    connect()
    if (!post(...args)) throw new TimerError('commandFailed')
  }

  return {
    ownsAlerts: true,
    start(seconds, label, recipe = '') {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
      command('timers', 'start', { id, seconds, label, recipe })
      // Never retried: the app may still start it, and a second start would ring twice.
      unconfirmed.set(id, setTimeout(() => {
        unconfirmed.delete(id)
        subs.failed(new TimerError('commandFailed'))
      }, START_CONFIRM_MS))
      return id
    },
    togglePause: (id) => command('timers', 'toggle', { id }),
    addTime: (id, seconds) => command('timers', 'add', { id, seconds }),
    remove: (id) => command('timers', 'remove', { id }),
    getSnapshot: () => timers,
    subscribe(listener, onDone, onError) {
      connect()
      return subs.add({ listener, onDone, onError })
    },
  }
}

export function createTimerBackend(): TimerBackend {
  return isNativeApp() && supportsComponent('timers') ? createNativeBackend() : createWebBackend()
}

let current: TimerBackend | null = null

/** This document's backend, chosen on first use and never switched. */
export function timerBackend(): TimerBackend {
  return (current ??= createTimerBackend())
}

/** Tests only: replace or forget the document's backend. */
export function setTimerBackend(backend: TimerBackend | null): void {
  current = backend
}
