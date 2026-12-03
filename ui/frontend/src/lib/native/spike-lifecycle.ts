// P1-0 navigator spike only; never merged. main.tsx installs this only in a
// VITE_PAR_SPIKE=1 build. Contract: mobile/spike/README.md.
//
// It runs on main's navigation seam (lib/native/navigation.ts): the seam
// proposes links (visitProposed), runs inbound navigate, back and refresh, and
// the overlay stack posts overlayState. The spike posts only visitStarted /
// visitRendered / visitCompleted {path}, with content-ready timing, and in a
// spike build NativeNavigationHost leaves those to it. Everything else it knows
// (visit IDs, outcomes, restore reports, timings) goes only to window.__parSpike.
import { isNativeApp } from './app-mode.ts'
import { post } from './bridge.ts'
import type { VisitCompletedPayload, VisitRenderedPayload, VisitStartedPayload } from './bridge-types.ts'
import { isServerPath } from './navigation.ts'
import { pushOverlay } from './overlay-stack.ts'

export type VisitAction = 'load' | 'advance' | 'replace' | 'restore'
/** Who started the visit: the document load, a Hotwire `startVisit`, a native `navigate`, or the page itself. */
export type VisitSource = 'document' | 'turbo' | 'native' | 'web'
export type NavigationType = 'POP' | 'PUSH' | 'REPLACE'

/** A committed React Router location. `idx` is BrowserRouter's `history.state.idx`. */
export type RouterEntry = { key: string; idx: number; path: string }

export interface RouterPort {
  navigate(path: string, replace: boolean): void
  go(delta: number): void
}

export type ScrollPosition = { container: 'document' | 'element'; top: number; left: number }

export interface ViewPort {
  readonly origin: string
  /** `history.state.key` now. It runs ahead of the committed key while a navigation is in flight. */
  historyKey(): string | undefined
  readScroll(): ScrollPosition
  writeScroll(position: ScrollPosition): void
  /** Scrolls to the element named by `anchor`, or to the top. */
  scrollToAnchor(anchor: string | undefined): void
  /** Two animation frames, or at once while the document is hidden: the adapters' repaint rule. */
  afterRepaint(callback: () => void): void
  now(): number
  setTimer(callback: () => void, ms: number): () => void
}

export type RestoreReport = {
  outcome: 'restored' | 'missing-id' | 'path-mismatch'
  expectedKey?: string
  scroll?: { expected: ScrollPosition; actual: ScrollPosition }
}

export type VisitOutcome =
  | { kind: 'rendered'; key: string; restore?: RestoreReport }
  | { kind: 'failed'; status: number; reason: string }
  | { kind: 'cancelled'; reason: string }

export type LifecycleEvent = 'visitProposed' | 'visitStarted' | 'visitRendered' | 'visitCompleted' | 'overlayState'
export type Emit = (event: LifecycleEvent, data: Record<string, unknown>) => void

export type VisitRequest = {
  location: string
  action: 'advance' | 'replace' | 'restore'
  restorationId?: string | null
  id?: string
  source: VisitSource
}

export type VisitHandle = {
  readonly id: string
  /** The entry's restoration ID once the visit lands: the requested one, or a new one. */
  readonly restorationId: string
  readonly outcome: Promise<VisitOutcome>
  cancel(reason?: string): void
}

/** Registers the open overlay with main's overlay stack; `close` runs on native back. Returns its release. */
export type OverlayRegistry = (close: () => void) => () => void

export type LifecycleOptions = {
  initialPath?: string
  newId?: () => string
  timeoutMs?: number
  overlayRegistry?: OverlayRegistry
  /** True when a Hotwire adapter is coming (A's TurboSessionChannel exists), so a link must wait for it. */
  turboExpected?: () => boolean
}

export const VISIT_TIMEOUT_MS = 15_000
export const OVERLAY_ID = 'par-spike-overlay'

type Entry = { idx: number; path: string; rid?: string; scroll?: ScrollPosition }
type Readiness = { ok: true } | { ok: false; status: number; reason: string }

type Visit = {
  id: string
  action: VisitAction
  source: VisitSource
  path: string
  restorationId: string
  startedAt: number
  boundKey?: string
  expectedKey?: string
  restore?: RestoreReport
  rendering: boolean
  done: boolean
  outcome: Promise<VisitOutcome>
  resolve(outcome: VisitOutcome): void
  clearTimer(): void
}

export function randomId(): string {
  const bytes = new Uint8Array(16)
  if (typeof globalThis.crypto?.getRandomValues === 'function') globalThis.crypto.getRandomValues(bytes)
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256)
  const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

const withoutHash = (path: string) => path.split('#')[0]

function hashOf(path: string): string | undefined {
  const index = path.indexOf('#')
  return index === -1 ? undefined : decodeURIComponent(path.slice(index + 1))
}

export class SpikeLifecycle {
  private readonly view: ViewPort
  private readonly emitEvent: Emit
  private readonly newId: () => string
  private readonly timeoutMs: number
  private readonly overlayRegistry: OverlayRegistry
  private releaseOverlay: (() => void) | null = null
  private readonly turboExpected: () => boolean
  private heldLink: URL | null = null
  private router: RouterPort | null = null
  private committed: RouterEntry | null = null
  private readonly entries = new Map<string, Entry>()
  private readonly keyByRid = new Map<string, string>()
  private readonly readiness = new Map<string, Readiness>()
  private visit: Visit | null = null
  private settled = false
  private readonly settledListeners: Array<() => void> = []
  private proposer: ((url: URL) => void) | null = null
  private overlayOpen = false
  private readonly overlayListeners = new Set<() => void>()

  constructor(view: ViewPort, emit: Emit, options: LifecycleOptions = {}) {
    this.view = view
    this.emitEvent = emit
    this.newId = options.newId ?? randomId
    this.timeoutMs = options.timeoutMs ?? VISIT_TIMEOUT_MS
    this.overlayRegistry = options.overlayRegistry ?? (() => () => {})
    this.turboExpected = options.turboExpected ?? (() => false)
    // Posted before React renders: the web-to-native readiness signal, with no native emit needed.
    this.begin({ id: this.newId(), action: 'load', source: 'document', path: options.initialPath ?? '/', restorationId: this.newId() })
  }

  attachRouter(router: RouterPort): void {
    this.router = router
  }

  get currentEntry(): RouterEntry | null {
    return this.committed
  }

  /** The current entry's restoration ID, assigned on first request. */
  restorationIdentifier(): string {
    const key = this.committed?.key
    if (key === undefined) return ''
    const entry = this.entries.get(key)
    if (entry?.rid) return entry.rid
    const rid = this.newId()
    this.assignRid(key, rid)
    return rid
  }

  scrollToAnchor(anchor: string | undefined): void {
    this.view.scrollToAnchor(anchor)
  }

  /** Runs once, after the document's first visit renders or fails. */
  onFirstSettled(listener: () => void): void {
    if (this.settled) listener()
    else this.settledListeners.push(listener)
  }

  // Router and page reports

  routeChanged(entry: RouterEntry, type: NavigationType): void {
    if (this.committed?.key === entry.key) return
    const previous = this.committed
    const previousEntry = previous ? this.entries.get(previous.key) : undefined
    this.prune(entry, type)
    const known = this.entries.get(entry.key)
    this.entries.set(entry.key, { ...known, idx: entry.idx, path: entry.path })
    const first = previous === null
    // The content that was ready is unmounted; coming back has to report again.
    if (this.committed) this.readiness.delete(this.committed.key)
    this.committed = entry

    // P0-11a's rule: a page replacing its own URL (Library syncing its query on
    // mount) is the same visit. The entry keeps its ID and scroll, and a visit
    // that has landed follows it to the new key. A visit that has not landed
    // yet made this commit itself (a refresh, a missing-ID restore) and binds below.
    const inFlight = this.visit && !this.visit.done ? this.visit : null
    const landed = inFlight === null || inFlight.boundKey !== undefined
    if (!first && type === 'REPLACE' && previous.path === entry.path && landed) {
      if (previousEntry?.rid) this.assignRid(entry.key, previousEntry.rid)
      const moved = this.entries.get(entry.key)
      if (moved && previousEntry?.scroll) moved.scroll = previousEntry.scroll
      if (inFlight?.boundKey === previous.key) {
        if (inFlight.expectedKey === previous.key) inFlight.expectedKey = entry.key
        if (inFlight.restore?.expectedKey === previous.key) inFlight.restore.expectedKey = entry.key
        inFlight.boundKey = entry.key
        this.check(inFlight)
      }
      return
    }

    const visit = this.visit
    if (visit && !visit.done) {
      if (visit.rendering) {
        this.finish(visit, { kind: 'cancelled', reason: 'navigated-away' })
      } else if (visit.expectedKey !== undefined) {
        if (entry.key === visit.expectedKey) this.bind(visit, entry)
        else this.finish(visit, { kind: 'failed', status: 0, reason: 'restore-key-mismatch' })
        return
      } else if (visit.boundKey !== undefined || withoutHash(entry.path) === withoutHash(visit.path)) {
        // Lands on its target, then follows redirects wherever the router finally commits.
        this.bind(visit, entry)
        return
      } else {
        // A commit from the visit this one superseded.
        return
      }
    }
    if (first) return
    this.untracked(entry, type, known !== undefined)
  }

  routeReady(key: string): void {
    this.mark(key, { ok: true })
  }

  routeFailed(key: string, status: number, reason: string): void {
    this.mark(key, { ok: false, status, reason })
  }

  /** From scroll events. Ignored mid-visit, so a half-swapped page cannot overwrite the saved position. */
  recordScroll(): void {
    if (this.visit && !this.visit.done) return
    this.saveScroll()
  }

  // Visits

  start(request: VisitRequest): VisitHandle {
    const path = this.samePath(request.location)
    const prior = this.visit
    if (prior && !prior.done) this.finish(prior, { kind: 'cancelled', reason: 'superseded' })
    this.saveScroll()
    const requested = request.restorationId || ''
    const visit = this.begin({
      id: request.id ?? this.newId(),
      action: request.action,
      source: request.source,
      path: path ?? request.location,
      restorationId: requested || this.newId(),
    })
    const handle: VisitHandle = {
      id: visit.id,
      restorationId: visit.restorationId,
      outcome: visit.outcome,
      cancel: (reason = 'cancelled') => this.finish(visit, { kind: 'cancelled', reason }),
    }
    if (path === null) this.finish(visit, { kind: 'failed', status: 0, reason: 'cross-origin' })
    else if (!this.router || !this.committed) this.finish(visit, { kind: 'failed', status: 0, reason: 'router-not-ready' })
    else if (request.action === 'restore') this.restore(visit, requested, this.router, this.committed)
    else this.router.navigate(path, request.action === 'replace')
    return handle
  }

  propose(url: URL, via: 'turbo' | 'par'): void {
    this.emitEvent('visitProposed', {
      url: url.href,
      path: url.pathname + url.search + url.hash,
      action: 'advance',
      navigator: via,
      t: this.view.now(),
    })
  }

  /** The Turbo shim takes link proposals once a Hotwire adapter registers; a link held until then goes after its setup. */
  setProposer(proposer: ((url: URL) => void) | null): void {
    this.proposer = proposer
    const held = this.heldLink
    this.heldLink = null
    if (proposer && held) this.view.setTimer(() => this.proposer?.(held), 0)
  }

  /**
   * Hands an eligible link to Turbo. Before the adapter registers, A would drop
   * the tap (it ignores par proposals), so the latest one is held for it.
   * False leaves the link to main's seam (AppLink, click interceptor).
   */
  followLink(url: URL): boolean {
    if (this.proposer) {
      this.proposer(url)
      return true
    }
    if (!this.turboExpected()) return false
    this.heldLink = url
    return true
  }

  // Overlay and native back

  get overlay(): boolean {
    return this.overlayOpen
  }

  setOverlay(open: boolean, reason = 'web'): void {
    if (open === this.overlayOpen) return
    this.overlayOpen = open
    if (open) {
      this.releaseOverlay = this.overlayRegistry(() => this.setOverlay(false, 'back'))
    } else {
      this.releaseOverlay?.()
      this.releaseOverlay = null
    }
    this.emitEvent('overlayState', { open, id: OVERLAY_ID, reason, t: this.view.now() })
    for (const listener of [...this.overlayListeners]) listener()
  }

  subscribeOverlay(listener: () => void): () => void {
    this.overlayListeners.add(listener)
    return () => {
      this.overlayListeners.delete(listener)
    }
  }

  // Internals

  private begin(fields: Pick<Visit, 'id' | 'action' | 'source' | 'path' | 'restorationId'>): Visit {
    let resolve: (outcome: VisitOutcome) => void = () => {}
    const outcome = new Promise<VisitOutcome>((settle) => {
      resolve = settle
    })
    const visit: Visit = { ...fields, startedAt: this.view.now(), rendering: false, done: false, outcome, resolve, clearTimer: () => {} }
    this.visit = visit
    this.emitEvent('visitStarted', this.payload(visit))
    visit.clearTimer = this.view.setTimer(() => this.finish(visit, { kind: 'failed', status: 0, reason: 'timeout' }), this.timeoutMs)
    return visit
  }

  private restore(visit: Visit, rid: string, router: RouterPort, committed: RouterEntry): void {
    const key = rid ? this.keyByRid.get(rid) : undefined
    const entry = key === undefined ? undefined : this.entries.get(key)
    const sameIdxElsewhere = entry !== undefined && entry.idx === committed.idx && key !== committed.key
    if (key === undefined || entry === undefined || sameIdxElsewhere || withoutHash(entry.path) !== withoutHash(visit.path)) {
      visit.restore = { outcome: entry === undefined ? 'missing-id' : 'path-mismatch' }
      // Replace, never push: a duplicate entry would make the unknown ID look restored.
      router.navigate(visit.path, true)
      return
    }
    visit.expectedKey = key
    visit.restore = { outcome: 'restored', expectedKey: key }
    if (key === committed.key) this.bind(visit, committed)
    else router.go(entry.idx - committed.idx)
  }

  private untracked(entry: RouterEntry, type: NavigationType, known: boolean): void {
    const action = type === 'POP' ? 'restore' : type === 'REPLACE' ? 'replace' : 'advance'
    const rid = this.entries.get(entry.key)?.rid
    const visit = this.begin({ id: this.newId(), action, source: 'web', path: entry.path, restorationId: rid ?? this.newId() })
    if (action === 'restore') visit.restore = known && rid ? { outcome: 'restored', expectedKey: entry.key } : { outcome: 'missing-id' }
    this.bind(visit, entry)
  }

  private bind(visit: Visit, entry: RouterEntry): void {
    visit.boundKey = entry.key
    if (visit.restore?.outcome !== 'restored') this.assignRid(entry.key, visit.restorationId)
    this.check(visit)
  }

  private mark(key: string, state: Readiness): void {
    const previous = this.readiness.get(key)
    if (previous && previous.ok === state.ok) return
    this.readiness.set(key, state)
    const visit = this.visit
    if (visit && visit.boundKey === key) this.check(visit)
  }

  private check(visit: Visit): void {
    if (visit.done || visit.rendering || visit.boundKey === undefined) return
    const state = this.readiness.get(visit.boundKey)
    if (!state) return
    if (!state.ok) this.finish(visit, { kind: 'failed', status: state.status, reason: state.reason })
    else this.render(visit, visit.boundKey)
  }

  private render(visit: Visit, key: string): void {
    visit.rendering = true
    const restoring = visit.action === 'restore' && visit.restore?.outcome === 'restored'
    const saved = restoring ? this.entries.get(key)?.scroll : undefined
    if (saved) this.view.writeScroll(saved)
    else if (visit.action !== 'load') this.view.scrollToAnchor(hashOf(visit.path))
    this.view.afterRepaint(() => {
      if (visit.done) return
      // boundKey, not key: a same-path replace may have moved the visit meanwhile.
      const landed = visit.boundKey ?? key
      if (this.committed?.key !== landed) {
        this.finish(visit, { kind: 'cancelled', reason: 'navigated-away' })
        return
      }
      if (saved && visit.restore) visit.restore.scroll = { expected: saved, actual: this.view.readScroll() }
      this.emitEvent('visitRendered', this.payload(visit))
      this.finish(visit, { kind: 'rendered', key: landed, restore: visit.restore })
    })
  }

  private finish(visit: Visit, outcome: VisitOutcome): void {
    if (visit.done) return
    visit.done = true
    visit.clearTimer()
    if (outcome.kind === 'rendered') this.emitEvent('visitCompleted', this.payload(visit, { outcome: 'completed' }))
    else if (outcome.kind === 'failed') this.emitEvent('visitCompleted', this.payload(visit, { outcome: 'failed', status: outcome.status, reason: outcome.reason }))
    else this.emitEvent('visitCompleted', this.payload(visit, { outcome: 'cancelled', reason: outcome.reason }))
    if (this.visit === visit) this.visit = null
    visit.resolve(outcome)
    if (visit.action === 'load' && !this.settled) {
      this.settled = true
      for (const listener of this.settledListeners.splice(0)) listener()
    }
  }

  private payload(visit: Visit, extra: Record<string, unknown> = {}): Record<string, unknown> {
    const now = this.view.now()
    return {
      visitId: visit.id,
      action: visit.action,
      source: visit.source,
      url: new URL(visit.path, this.view.origin).href,
      path: visit.path,
      restorationId: visit.restorationId,
      ...(visit.boundKey === undefined ? {} : { routerKey: visit.boundKey }),
      ...(visit.restore === undefined ? {} : { restore: visit.restore }),
      t: now,
      sinceStartMs: now - visit.startedAt,
      ...extra,
    }
  }

  private saveScroll(): void {
    const committed = this.committed
    if (!committed) return
    const historyKey = this.view.historyKey()
    if (historyKey !== undefined && historyKey !== committed.key) return
    const entry = this.entries.get(committed.key)
    if (entry) entry.scroll = this.view.readScroll()
  }

  /**
   * A same-origin path with search and hash, or null for another origin.
   * Without the harness's par_locale, which main.tsx strips from the first
   * load: Hotwire keeps a tab's first URL as its destination and restores to it.
   */
  private samePath(location: string): string | null {
    let url: URL
    try {
      url = new URL(location, this.view.origin)
    } catch {
      return null
    }
    url.searchParams.delete('par_locale')
    return url.origin === this.view.origin ? url.pathname + url.search + url.hash : null
  }

  private assignRid(key: string, rid: string): void {
    const entry = this.entries.get(key)
    if (!entry) return
    if (entry.rid && entry.rid !== rid && this.keyByRid.get(entry.rid) === key) this.keyByRid.delete(entry.rid)
    const previousKey = this.keyByRid.get(rid)
    if (previousKey !== undefined && previousKey !== key) {
      const previous = this.entries.get(previousKey)
      if (previous) previous.rid = undefined
    }
    entry.rid = rid
    this.keyByRid.set(rid, key)
  }

  /** A push drops every forward entry, a replace drops the entry it replaced, as the browser does. */
  private prune(entry: RouterEntry, type: NavigationType): void {
    if (type === 'POP') return
    for (const [key, existing] of [...this.entries]) {
      if (key === entry.key) continue
      if (type === 'PUSH' ? existing.idx >= entry.idx : existing.idx === entry.idx) {
        this.entries.delete(key)
        this.readiness.delete(key)
        if (existing.rid && this.keyByRid.get(existing.rid) === key) this.keyByRid.delete(existing.rid)
      }
    }
  }
}

// Link routing

type ClickLike = {
  defaultPrevented: boolean
  button: number
  metaKey: boolean
  ctrlKey: boolean
  shiftKey: boolean
  altKey: boolean
  target: unknown
}

type AnchorLike = {
  href: string
  getAttribute(name: string): string | null
  hasAttribute(name: string): boolean
  closest(selector: string): unknown
}

/**
 * The wire message for a lifecycle event, or null when the spike sends none: a
 * failed or cancelled visit, and proposals and overlay state, which main's
 * seam posts itself.
 */
export function wireMessage(event: LifecycleEvent, data: Record<string, unknown>): WireMessage | null {
  const path = String(data.path)
  switch (event) {
    case 'visitProposed':
    case 'overlayState':
      return null
    case 'visitStarted':
    case 'visitRendered':
      return { event, data: { path } }
    case 'visitCompleted':
      return data.outcome === 'completed' ? { event, data: { path } } : null
  }
}

export type WireMessage =
  | { event: 'visitStarted'; data: VisitStartedPayload }
  | { event: 'visitRendered'; data: VisitRenderedPayload }
  | { event: 'visitCompleted'; data: VisitCompletedPayload }

function postWire(message: WireMessage): void {
  post('app', message.event, message.data)
}

/** The URL of a plain left click on a same-origin SPA link, as Turbo Drive would take it; otherwise null. */
export function eligibleLink(event: ClickLike, origin: string): URL | null {
  if (event.defaultPrevented || event.button !== 0) return null
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null
  const target = event.target as { closest?: (selector: string) => unknown } | null
  const anchor = (typeof target?.closest === 'function' ? target.closest('a[href]') : null) as AnchorLike | null
  if (!anchor) return null
  const frame = anchor.getAttribute('target')
  if ((frame && frame !== '_self') || anchor.hasAttribute('download')) return null
  if (anchor.closest('[data-native-ignore]') || anchor.closest('[data-turbo="false"]')) return null
  let url: URL
  let decoded: string
  try {
    url = new URL(anchor.href, origin)
    decoded = decodeURIComponent(url.pathname)
  } catch {
    return null
  }
  if (url.origin !== origin || isServerPath(url.pathname) || isServerPath(decoded)) return null
  return url
}

// Browser install

/** window.__parSpike: what the native lanes read with evaluateJavascript. */
type SpikeDebug = {
  lifecycle: SpikeLifecycle
  /** Every lifecycle event with its full diagnostic payload, newest last. */
  events: Array<{ event: LifecycleEvent; data: Record<string, unknown> }>
  /** The scroll position of the container the lifecycle saves and restores. */
  scroll: () => ScrollPosition
}

declare global {
  interface Window {
    __parSpike?: SpikeDebug
  }
}

let active: SpikeLifecycle | null = null

export function spikeLifecycle(): SpikeLifecycle | null {
  return active
}

function browserView(win: Window): ViewPort {
  const doc = win.document
  // The route's own scroll container when it has one (the app shell's content pane), else the document.
  const scroller = (): Element | null => {
    let node = doc.querySelector('[data-par-route]')?.parentElement ?? null
    while (node && node !== doc.body && node !== doc.documentElement) {
      if (/(auto|scroll)/.test(win.getComputedStyle(node).overflowY) && node.scrollHeight > node.clientHeight) return node
      node = node.parentElement
    }
    return null
  }
  return {
    origin: win.location.origin,
    historyKey() {
      const state: unknown = win.history.state
      const key = typeof state === 'object' && state !== null ? (state as { key?: unknown }).key : undefined
      return typeof key === 'string' ? key : undefined
    },
    readScroll() {
      const element = scroller()
      return element
        ? { container: 'element', top: element.scrollTop, left: element.scrollLeft }
        : { container: 'document', top: win.scrollY, left: win.scrollX }
    },
    writeScroll(position) {
      const element = position.container === 'element' ? scroller() : null
      if (element) element.scrollTo(position.left, position.top)
      else win.scrollTo(position.left, position.top)
    },
    scrollToAnchor(anchor) {
      const target = anchor ? (doc.getElementById(anchor) ?? doc.querySelector(`a[name="${CSS.escape(anchor)}"]`)) : null
      if (target) {
        target.scrollIntoView()
        return
      }
      scroller()?.scrollTo(0, 0)
      win.scrollTo(0, 0)
    },
    afterRepaint(callback) {
      if (doc.hidden) callback()
      else win.requestAnimationFrame(() => win.requestAnimationFrame(callback))
    },
    now: () => win.performance.now(),
    setTimer(callback, ms) {
      const id = win.setTimeout(callback, ms)
      return () => win.clearTimeout(id)
    },
  }
}

const EVENT_LOG_LIMIT = 200

/** Installs the lifecycle before React renders. Only main.tsx calls this, and only in a spike build. */
export function installSpikeLifecycle(win: Window = window): SpikeLifecycle {
  if (active) return active
  const events: SpikeDebug['events'] = []
  const emit: Emit = (event, data) => {
    events.push({ event, data })
    if (events.length > EVENT_LOG_LIMIT) events.shift()
    const message = isNativeApp() ? wireMessage(event, data) : null
    if (message) postWire(message)
  }
  const { pathname, search, hash } = win.location
  const view = browserView(win)
  const lifecycle = new SpikeLifecycle(view, emit, {
    initialPath: pathname + search + hash,
    overlayRegistry: (close) => pushOverlay(close),
    turboExpected: () => 'TurboSessionChannel' in win,
  })
  active = lifecycle
  win.__parSpike = { lifecycle, events, scroll: () => view.readScroll() }
  // The lifecycle restores scroll itself, after the restored content is ready.
  win.history.scrollRestoration = 'manual'

  win.document.addEventListener(
    'click',
    (event) => {
      const url = eligibleLink(event, win.location.origin)
      if (url && lifecycle.followLink(url)) event.preventDefault()
    },
    true,
  )
  let scrollQueued = false
  win.addEventListener(
    'scroll',
    () => {
      if (scrollQueued) return
      scrollQueued = true
      win.requestAnimationFrame(() => {
        scrollQueued = false
        lifecycle.recordScroll()
      })
    },
    { capture: true, passive: true },
  )
  return lifecycle
}
