// Test support for spike-lifecycle.test.ts and turbo-shim.test.ts (P1-0 spike only).
import type { NavigationType, RouterEntry, RouterPort, ScrollPosition, SpikeLifecycle, ViewPort } from './spike-lifecycle.ts'

export const ORIGIN = 'http://localhost:5006'

export class FakeView implements ViewPort {
  readonly origin = ORIGIN
  scroll: ScrollPosition = { container: 'element', top: 0, left: 0 }
  readonly frames: Array<() => void> = []
  readonly timers = new Map<number, () => void>()
  readonly anchors: Array<string | undefined> = []
  clock = 0
  browser: FakeBrowser | null = null
  private nextTimer = 0

  historyKey(): string | undefined {
    return this.browser?.stateKey
  }

  readScroll(): ScrollPosition {
    return { ...this.scroll }
  }

  writeScroll(position: ScrollPosition): void {
    this.scroll = { ...position }
  }

  scrollToAnchor(anchor: string | undefined): void {
    this.anchors.push(anchor)
    if (!anchor) this.scroll = { ...this.scroll, top: 0, left: 0 }
  }

  afterRepaint(callback: () => void): void {
    this.frames.push(callback)
  }

  now(): number {
    return this.clock
  }

  setTimer(callback: () => void): () => void {
    const id = ++this.nextTimer
    this.timers.set(id, callback)
    return () => {
      this.timers.delete(id)
    }
  }

  fireTimers(): void {
    for (const [id, callback] of [...this.timers]) {
      this.timers.delete(id)
      callback()
    }
  }
}

type Commit = { entry: RouterEntry; type: NavigationType } | { delta: number }

/**
 * BrowserRouter as the lifecycle sees it: pushState and replaceState move
 * history.state at once, history.go moves it on the later popstate, and every
 * commit runs twice the way Strict Mode runs effects. Pages report ready unless
 * their path is held or failing.
 */
export class FakeBrowser implements RouterPort {
  readonly stack: RouterEntry[]
  index = 0
  stateKey: string
  readonly held = new Set<string>()
  readonly failing = new Map<string, number>()
  readonly log: string[] = []
  private readonly queue: Commit[] = []
  private readonly lifecycle: SpikeLifecycle
  private keys = 0

  constructor(lifecycle: SpikeLifecycle, view: FakeView, initialPath: string) {
    this.lifecycle = lifecycle
    view.browser = this
    const entry = { key: 'default', idx: 0, path: initialPath }
    this.stack = [entry]
    this.stateKey = entry.key
    lifecycle.attachRouter(this)
    this.queue.push({ entry, type: 'POP' })
  }

  get current(): RouterEntry {
    return this.stack[this.index]
  }

  navigate(path: string, replace: boolean): void {
    const entry = { key: `k${++this.keys}`, idx: replace ? this.index : this.index + 1, path }
    if (replace) this.stack[this.index] = entry
    else {
      this.stack.splice(this.index + 1, this.stack.length, entry)
      this.index++
    }
    this.stateKey = entry.key
    this.log.push(`${replace ? 'replace' : 'push'} ${path}`)
    this.queue.push({ entry, type: replace ? 'REPLACE' : 'PUSH' })
  }

  go(delta: number): void {
    this.log.push(`go ${delta}`)
    this.queue.push({ delta })
  }

  release(path: string): void {
    this.held.delete(path)
    if (this.current.path === path) this.report(this.current)
  }

  /** Runs queued commits; true if there were any. */
  flush(): boolean {
    const commits = this.queue.splice(0)
    for (const commit of commits) {
      let entry: RouterEntry
      let type: NavigationType
      if ('delta' in commit) {
        this.index = Math.max(0, Math.min(this.stack.length - 1, this.index + commit.delta))
        entry = this.current
        this.stateKey = entry.key
        type = 'POP'
      } else {
        entry = commit.entry
        type = commit.type
      }
      this.lifecycle.routeChanged(entry, type)
      this.lifecycle.routeChanged(entry, type)
      this.report(entry)
    }
    return commits.length > 0
  }

  private report(entry: RouterEntry): void {
    if (this.held.has(entry.path)) return
    const status = this.failing.get(entry.path)
    for (let i = 0; i < 2; i++) {
      if (status === undefined) this.lifecycle.routeReady(entry.key)
      else this.lifecycle.routeFailed(entry.key, status, `HTTP ${status}`)
    }
  }
}

const tick = () => new Promise<void>((resolve) => setTimeout(resolve, 0))

/** Commits, repaints and microtasks until nothing is left to do. */
export async function settle(view: FakeView, browser: FakeBrowser): Promise<void> {
  for (let round = 0; round < 100; round++) {
    await tick()
    let worked = browser.flush()
    const frames = view.frames.splice(0)
    for (const frame of frames) frame()
    worked = worked || frames.length > 0
    await tick()
    if (!worked && view.frames.length === 0) return
  }
  throw new Error('did not settle')
}

export type Recorded = { event: string } & Record<string, unknown>

export function recorder(): { events: Recorded[]; emit: (event: string, data: Record<string, unknown>) => void } {
  const events: Recorded[] = []
  return { events, emit: (event, data) => events.push({ event, ...data }) }
}

export function sequentialIds(prefix = 'id'): () => string {
  let next = 0
  return () => `${prefix}${++next}`
}
