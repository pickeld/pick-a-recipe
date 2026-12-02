// P1-0 navigator spike only; never merged. Variant A's `window.Turbo`.
//
// Implements exactly what the pinned adapters call: hotwire-native-ios 1.3.1
// Source/Turbo/WebView/turbo.js and hotwire-native-android 1.4.1
// core/src/main/assets/js/turbo.js. Turbo itself is not bundled. The router
// transition stands in for Turbo's fetch, and a visit renders only when the
// target route reports its content ready.
import { randomId } from './spike-lifecycle.ts'
import type { SpikeLifecycle, VisitHandle, VisitOutcome } from './spike-lifecycle.ts'

export type TurboAction = 'advance' | 'replace' | 'restore'
export type TurboVisitOptions = { action?: TurboAction } & Record<string, unknown>

/** The adapter methods Turbo calls. Both pinned adapters implement all of them. */
export interface TurboNativeAdapter {
  visitProposedToLocation(location: URL, options: TurboVisitOptions): void
  visitStarted(visit: TurboVisit): void
  visitRequestStarted(visit: TurboVisit): void
  visitRequestCompleted(visit: TurboVisit): void
  visitRequestFailedWithStatusCode(visit: TurboVisit, statusCode: number): void
  visitRequestFinished(visit: TurboVisit): void
  visitRendered(visit: TurboVisit): void
  visitCompleted(visit: TurboVisit): void
}

export type TurboVisitState = 'initialized' | 'started' | 'completed' | 'failed' | 'canceled'

export type ShimCounters = { cacheSnapshot: number; clearCache: number }

function getAnchor(url: URL): string | undefined {
  if (url.hash) return url.hash.slice(1)
  const match = url.href.match(/#(.*)$/)
  return match ? match[1] : undefined
}

function getRequestURL(url: URL): string {
  const anchor = getAnchor(url)
  return anchor != null ? url.href.slice(0, -(anchor.length + 1)) : url.href
}

export class TurboVisit {
  readonly identifier: string
  readonly location: URL
  readonly action: TurboAction
  readonly restorationIdentifier: string
  readonly isPageRefresh: boolean
  state: TurboVisitState = 'initialized'
  private readonly shim: TurboShim
  private readonly requestedRestorationIdentifier: string
  private handle: VisitHandle | null = null
  private historyChanged = false
  private responseLoaded = false

  constructor(shim: TurboShim, location: URL, action: TurboAction, restorationIdentifier: string, requested: string, isPageRefresh: boolean) {
    this.shim = shim
    this.identifier = shim.newId()
    this.location = location
    this.action = action
    this.restorationIdentifier = restorationIdentifier
    this.requestedRestorationIdentifier = requested
    this.isPageRefresh = isPageRefresh
  }

  /** No Turbo snapshots: React content readiness and native screenshots stay separate. */
  hasCachedSnapshot(): boolean {
    return false
  }

  start(): void {
    if (this.state !== 'initialized') return
    this.state = 'started'
    this.shim.adapter?.visitStarted(this)
  }

  issueRequest(): void {
    if (this.state !== 'started' || this.handle) return
    this.shim.adapter?.visitRequestStarted(this)
    // Turbo's changeHistory replaces rather than pushes when the location is unchanged.
    const unchanged = this.action === 'advance' && this.shim.location()?.href === this.location.href
    this.handle = this.shim.lifecycle.start({
      id: this.identifier,
      location: this.location.href,
      action: unchanged ? 'replace' : this.action,
      // A restore needs the ID native asked for, so an unknown one is reported as missing.
      restorationId: this.action === 'restore' ? this.requestedRestorationIdentifier : this.restorationIdentifier,
      source: 'turbo',
    })
    void this.handle.outcome.then((outcome) => this.settle(outcome))
  }

  /** The router transition owns the history entry; Turbo's pushState would duplicate it. */
  changeHistory(): void {
    this.historyChanged = true
  }

  get hasChangedHistory(): boolean {
    return this.historyChanged
  }

  loadCachedSnapshot(): void {}

  loadResponse(): void {
    if (this.state !== 'started' || this.responseLoaded) return
    this.responseLoaded = true
    // Turbo renders asynchronously, so visitRequestFinished arrives before visitRendered.
    queueMicrotask(() => {
      if (this.state !== 'started') return
      this.shim.adapter?.visitRendered(this)
      this.state = 'completed'
      this.shim.adapter?.visitCompleted(this)
    })
  }

  cancel(): void {
    if (this.state !== 'started') return
    this.state = 'canceled'
    this.handle?.cancel('turbo-cancel')
  }

  private settle(outcome: VisitOutcome): void {
    if (this.state !== 'started') return
    const adapter = this.shim.adapter
    if (outcome.kind === 'rendered') {
      adapter?.visitRequestCompleted(this)
      adapter?.visitRequestFinished(this)
    } else if (outcome.kind === 'failed') {
      this.state = 'failed'
      adapter?.visitRequestFailedWithStatusCode(this, outcome.status)
      adapter?.visitRequestFinished(this)
    } else {
      this.state = 'canceled'
    }
  }
}

export class TurboShim {
  readonly lifecycle: SpikeLifecycle
  readonly newId: () => string
  readonly counters: ShimCounters = { cacheSnapshot: 0, clearCache: 0 }
  adapter: TurboNativeAdapter | null = null
  currentVisit: TurboVisit | undefined
  private readonly origin: string

  readonly navigator: {
    readonly location: URL | undefined
    readonly restorationIdentifier: string
    readonly currentVisit: TurboVisit | undefined
    readonly view: { scrollToAnchorFromLocation(location: URL): void }
    startVisit(location: string | URL, restorationIdentifier?: string | null, options?: TurboVisitOptions): void
    locationWithActionIsSamePage(location: URL, action?: TurboAction): boolean
  }

  readonly session: { clearCache(): void; view: { cacheSnapshot(): void } }

  constructor(lifecycle: SpikeLifecycle, options: { origin: string; newId?: () => string }) {
    this.lifecycle = lifecycle
    this.origin = options.origin
    this.newId = options.newId ?? randomId
    const location = () => this.location()
    const currentVisit = () => this.currentVisit
    this.navigator = {
      get location() {
        return location()
      },
      get restorationIdentifier() {
        return lifecycle.restorationIdentifier()
      },
      get currentVisit() {
        return currentVisit()
      },
      view: {
        scrollToAnchorFromLocation: (anchorLocation: URL) => lifecycle.scrollToAnchor(getAnchor(anchorLocation)),
      },
      startVisit: (location, restorationIdentifier, visitOptions) => this.startVisit(location, restorationIdentifier, visitOptions),
      locationWithActionIsSamePage: (location, action) => this.locationWithActionIsSamePage(location, action),
    }
    this.session = {
      clearCache: () => {
        this.counters.clearCache++
      },
      view: {
        cacheSnapshot: () => {
          this.counters.cacheSnapshot++
        },
      },
    }
  }

  registerAdapter(adapter: TurboNativeAdapter): void {
    this.adapter = adapter
    this.lifecycle.setProposer((url) => {
      this.lifecycle.propose(url, 'turbo')
      adapter.visitProposedToLocation(url, { action: 'advance' })
    })
  }

  location(): URL | undefined {
    const entry = this.lifecycle.currentEntry
    return entry ? new URL(entry.path, this.origin) : undefined
  }

  startVisit(locatable: string | URL, restorationIdentifier?: string | null, options: TurboVisitOptions = {}): void {
    this.stop()
    const location = new URL(String(locatable), this.origin)
    const action: TurboAction = options.action ?? 'advance'
    const requested = restorationIdentifier || ''
    const current = this.location()
    const isPageRefresh = action === 'replace' && current !== undefined && current.pathname === location.pathname
    this.currentVisit = new TurboVisit(this, location, action, requested || this.newId(), requested, isPageRefresh)
    this.currentVisit.start()
  }

  stop(): void {
    if (!this.currentVisit) return
    this.currentVisit.cancel()
    this.currentVisit = undefined
  }

  /** Turbo 8's rule, against the committed route rather than a rendered snapshot. */
  locationWithActionIsSamePage(location: URL, action?: TurboAction): boolean {
    const current = this.location()
    if (!current) return false
    const anchor = getAnchor(location)
    const currentAnchor = getAnchor(current)
    const isRestorationToTop = action === 'restore' && typeof anchor === 'undefined'
    return (
      action !== 'replace' &&
      getRequestURL(location) === getRequestURL(current) &&
      (isRestorationToTop || (anchor != null && anchor !== currentAnchor))
    )
  }
}

export type TurboGlobal = Pick<TurboShim, 'navigator' | 'session'> & { registerAdapter(adapter: TurboNativeAdapter): void }

declare global {
  interface Window {
    Turbo?: TurboGlobal
  }
}

/**
 * Defines `window.Turbo` now, before React renders, but keeps it undefined
 * until the first visit settles, then dispatches `turbo:load`. iOS injects
 * turbo.js at document end and Android at page finish, and both register at
 * once when Turbo exists, so this is what holds `pageLoaded` back until the
 * first route's content is ready.
 */
export function installTurboShim(win: Window, lifecycle: SpikeLifecycle): TurboShim {
  const shim = new TurboShim(lifecycle, { origin: win.location.origin })
  const turbo: TurboGlobal = {
    navigator: shim.navigator,
    session: shim.session,
    registerAdapter: (adapter) => shim.registerAdapter(adapter),
  }
  let exposed = false
  Object.defineProperty(win, 'Turbo', { configurable: true, get: () => (exposed ? turbo : undefined) })
  lifecycle.onFirstSettled(() => {
    exposed = true
    win.document.dispatchEvent(new Event('turbo:load'))
  })
  return shim
}
