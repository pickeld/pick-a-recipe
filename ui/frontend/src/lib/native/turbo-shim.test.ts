import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { FakeBrowser, FakeView, ORIGIN, recorder, sequentialIds, settle } from './spike-fakes.ts'
import { SpikeLifecycle } from './spike-lifecycle.ts'
import { installTurboShim, type TurboGlobal, type TurboVisit, type TurboVisitOptions } from './turbo-shim.ts'

/** One TurboSessionChannel message: `JSON.stringify({ name, args })` in turbo.js. */
type SessionCall = { name: string; args: unknown[] }

/**
 * hotwire-native-android 1.4.1 core/src/main/assets/js/turbo.js, ported line
 * for line where it touches Turbo. TurboSession calls are recorded instead of
 * posted. Turbolinks branches and touch tracking are left out.
 */
class FakeTurboNative {
  readonly calls: SessionCall[] = []
  currentVisit: TurboVisit | undefined
  private readonly win: { Turbo?: TurboGlobal; document: EventTarget }
  private readonly repaint: (callback: () => void) => void

  constructor(win: { Turbo?: TurboGlobal; document: EventTarget }, repaint: (callback: () => void) => void) {
    this.win = win
    this.repaint = repaint
  }

  private get turbo(): TurboGlobal {
    const turbo = this.win.Turbo
    if (!turbo) throw new Error('Failed to register the TurboNative adapter')
    return turbo
  }

  /** The bottom of turbo.js: register now if Turbo exists, else on turbo:load. */
  static inject(win: Window, repaint: (callback: () => void) => void): FakeTurboNative {
    const native = new FakeTurboNative(win, repaint)
    const setup = () => {
      native.registerAdapter()
      native.pageLoaded()
      win.document.removeEventListener('turbo:load', setup)
    }
    if (win.Turbo) setup()
    else win.document.addEventListener('turbo:load', setup)
    return native
  }

  registerAdapter() {
    this.turbo.registerAdapter(this)
    this.session('turboIsReady', true)
  }

  pageLoaded() {
    const restorationIdentifier = this.turbo.navigator.restorationIdentifier
    this.repaint(() => this.session('pageLoaded', restorationIdentifier))
  }

  visitLocationWithOptionsAndRestorationIdentifier(location: string, optionsJSON: string, restorationIdentifier: string) {
    const options = JSON.parse(optionsJSON) as TurboVisitOptions
    const action = options.action
    if (this.turbo.navigator.locationWithActionIsSamePage(new URL(location), action)) {
      this.turbo.navigator.startVisit(location, restorationIdentifier, { action: 'replace' })
    } else {
      this.turbo.navigator.startVisit(location, restorationIdentifier, options)
    }
  }

  restoreCurrentVisit() {
    this.win.document.dispatchEvent(new Event('native:restore'))
  }

  cacheSnapshot() {
    this.turbo.session.view.cacheSnapshot()
  }

  issueRequestForVisitWithIdentifier(identifier: string) {
    if (identifier == this.currentVisit?.identifier) this.currentVisit.issueRequest()
  }

  changeHistoryForVisitWithIdentifier(identifier: string) {
    if (identifier == this.currentVisit?.identifier) this.currentVisit.changeHistory()
  }

  loadCachedSnapshotForVisitWithIdentifier(identifier: string) {
    if (identifier == this.currentVisit?.identifier) this.currentVisit.loadCachedSnapshot()
  }

  loadResponseForVisitWithIdentifier(identifier: string) {
    if (identifier == this.currentVisit?.identifier) this.currentVisit.loadResponse()
  }

  cancelVisitWithIdentifier(identifier: string) {
    if (identifier == this.currentVisit?.identifier) this.currentVisit.cancel()
  }

  visitRenderedForColdBoot(visitIdentifier: string) {
    this.repaint(() => this.session('visitRendered', visitIdentifier))
  }

  visitProposedToLocation(location: URL, options: TurboVisitOptions) {
    if (this.turbo.navigator.locationWithActionIsSamePage(location, options.action)) {
      this.session('visitProposalScrollingToAnchor', location.toString(), JSON.stringify(options))
      this.turbo.navigator.view.scrollToAnchorFromLocation(location)
    } else if (this.turbo.navigator.location?.href === location.href) {
      this.session('visitProposalRefreshingPage', location.toString(), JSON.stringify(options))
      this.visitLocationWithOptionsAndRestorationIdentifier(location.toString(), JSON.stringify(options), this.turbo.navigator.restorationIdentifier)
    } else {
      this.session('visitProposedToLocation', location.toString(), JSON.stringify(options))
    }
  }

  visitStarted(visit: TurboVisit) {
    this.session('visitStarted', visit.identifier, visit.hasCachedSnapshot(), visit.isPageRefresh || false, visit.location.toString())
    this.currentVisit = visit
    this.issueRequestForVisitWithIdentifier(visit.identifier)
    this.changeHistoryForVisitWithIdentifier(visit.identifier)
    this.loadCachedSnapshotForVisitWithIdentifier(visit.identifier)
  }

  visitRequestStarted(visit: TurboVisit) {
    this.session('visitRequestStarted', visit.identifier)
  }

  visitRequestCompleted(visit: TurboVisit) {
    this.session('visitRequestCompleted', visit.identifier)
    this.loadResponseForVisitWithIdentifier(visit.identifier)
  }

  visitRequestFailedWithStatusCode(visit: TurboVisit, statusCode: number) {
    const location = visit.location.toString()
    if (statusCode <= 0) this.session('visitRequestFailedWithNonHttpStatusCode', location, visit.identifier, visit.hasCachedSnapshot())
    else this.session('visitRequestFailedWithStatusCode', location, visit.identifier, visit.hasCachedSnapshot(), statusCode)
  }

  visitRequestFinished(visit: TurboVisit) {
    this.session('visitRequestFinished', visit.identifier)
  }

  visitRendered(visit: TurboVisit) {
    this.repaint(() => this.session('visitRendered', visit.identifier))
  }

  visitCompleted(visit: TurboVisit) {
    this.repaint(() => this.session('visitCompleted', visit.identifier, visit.restorationIdentifier))
  }

  private session(name: string, ...args: unknown[]) {
    this.calls.push(JSON.parse(JSON.stringify({ name, args })))
  }
}

const ORDER = ['visitStarted', 'visitRequestStarted', 'visitRequestCompleted', 'visitRequestFinished', 'visitRendered', 'visitCompleted']

function setup(initialPath = '/library', injectLate = false) {
  const view = new FakeView()
  const { events, emit } = recorder()
  const lifecycle = new SpikeLifecycle(view, emit, { initialPath, newId: sequentialIds('v') })
  const browser = new FakeBrowser(lifecycle, view, initialPath)
  const document = new EventTarget()
  let loads = 0
  document.addEventListener('turbo:load', () => loads++)
  const win = { location: { origin: ORIGIN }, document } as unknown as Window
  const shim = installTurboShim(win, lifecycle)
  const repaint = (callback: () => void) => view.afterRepaint(callback)
  let native = injectLate ? null : FakeTurboNative.inject(win, repaint)
  const t = {
    view,
    events,
    lifecycle,
    browser,
    shim,
    win,
    document,
    loads: () => loads,
    get native(): FakeTurboNative {
      if (!native) throw new Error('adapter not injected')
      return native
    },
    inject() {
      native = FakeTurboNative.inject(win, repaint)
    },
    settle: () => settle(view, browser),
    /** Session.visitLocation: options as JSON, and "" when native holds no restoration ID. */
    visit(path: string, action: 'advance' | 'replace' | 'restore', restorationIdentifier = '') {
      t.native.calls.length = 0
      t.native.visitLocationWithOptionsAndRestorationIdentifier(new URL(path, ORIGIN).href, JSON.stringify({ action }), restorationIdentifier)
    },
    names: () => t.native.calls.map((call) => call.name),
    call: (name: string) => t.native.calls.find((call) => call.name === name),
    lastCompleted: () => t.events.filter((e) => e.event === 'visitCompleted').at(-1),
  }
  return t
}

describe('turbo shim with the Android 1.4.1 adapter', () => {
  it('keeps Turbo hidden until the first route renders, then loads the adapter once', async () => {
    const t = setup()
    assert.equal(t.win.Turbo, undefined)
    assert.equal(t.native.calls.length, 0)
    await t.settle()
    assert.equal(t.loads(), 1)
    assert.deepEqual(t.names(), ['turboIsReady', 'pageLoaded'])
    assert.deepEqual(t.native.calls[1].args, [t.lifecycle.restorationIdentifier()])
    assert.notEqual(t.native.calls[1].args[0], '')
  })

  it('registers at once when injected after the first render, as onPageFinished can be', async () => {
    const t = setup('/library', true)
    await t.settle()
    t.inject()
    await t.settle()
    assert.deepEqual(t.names(), ['turboIsReady', 'pageLoaded'])
  })

  it('answers a cold-boot visitRendered and a synthetic restore without touching history', async () => {
    const t = setup()
    await t.settle()
    let restores = 0
    t.document.addEventListener('native:restore', () => restores++)
    t.native.calls.length = 0
    t.native.visitRenderedForColdBoot('cold-1')
    t.native.restoreCurrentVisit()
    await t.settle()
    assert.deepEqual(t.native.calls, [{ name: 'visitRendered', args: ['cold-1'] }])
    assert.equal(restores, 1)
    assert.deepEqual(t.browser.log, [])
  })

  it('proposes a link, then pushes with the adapter callbacks in Turbo order', async () => {
    const t = setup()
    await t.settle()
    t.native.calls.length = 0
    assert.equal(t.lifecycle.followLink(new URL('/library/1', ORIGIN)), true)
    assert.deepEqual(t.native.calls, [
      { name: 'visitProposedToLocation', args: [`${ORIGIN}/library/1`, '{"action":"advance"}'] },
    ])
    assert.deepEqual(t.browser.log, [], 'nothing navigates before native answers')
    t.visit('/library/1', 'advance')
    await t.settle()
    assert.deepEqual(t.names(), ORDER)
    const [identifier, hasCachedSnapshot, isPageRefresh, location] = t.native.calls[0].args
    assert.deepEqual([hasCachedSnapshot, isPageRefresh, location], [false, false, `${ORIGIN}/library/1`])
    assert.ok(t.native.calls.every((call) => call.args[0] === identifier))
    assert.deepEqual(t.browser.log, ['push /library/1'])
    assert.deepEqual(t.call('visitCompleted')?.args, [identifier, t.lifecycle.restorationIdentifier()])
    assert.equal(t.events.find((e) => e.event === 'visitProposed')?.navigator, 'turbo')
  })

  it('replaces without a new history entry', async () => {
    const t = setup()
    await t.settle()
    t.visit('/library?sort=name', 'replace')
    await t.settle()
    assert.deepEqual(t.names(), ORDER)
    assert.equal(t.browser.stack.length, 1)
  })

  it('restores back after a second push, with scroll, and never guesses a dropped ID', async () => {
    const t = setup()
    await t.settle()
    const libraryRid = t.lifecycle.restorationIdentifier()
    t.view.scroll.top = 400
    t.visit('/library/1', 'advance')
    await t.settle()
    const firstRid = t.call('visitCompleted')?.args[1] as string
    t.view.scroll.top = 800
    t.lifecycle.recordScroll()

    t.visit('/library', 'restore', libraryRid)
    await t.settle()
    assert.deepEqual(t.names(), ORDER)
    assert.equal(t.call('visitCompleted')?.args[1], libraryRid)
    assert.equal(t.view.scroll.top, 400)
    assert.deepEqual(t.browser.log, ['push /library/1', 'go -1'])

    t.visit('/library/2', 'advance')
    await t.settle()
    t.visit('/library', 'restore', libraryRid)
    await t.settle()
    assert.equal(t.view.scroll.top, 400)
    assert.equal(t.browser.current.path, '/library')

    t.visit('/library/1', 'restore', firstRid)
    await t.settle()
    assert.deepEqual(t.browser.log.slice(-1), ['replace /library/1'])
    assert.equal(t.browser.stack.length, 2)
    assert.equal((t.lastCompleted()?.restore as { outcome: string } | undefined)?.outcome, 'missing-id')
  })

  it('cancels a visit mid-flight and restores the previous screen forward again', async () => {
    const t = setup()
    await t.settle()
    const libraryRid = t.lifecycle.restorationIdentifier()
    t.visit('/library/1', 'advance')
    await t.settle()
    const recipeRid = t.call('visitCompleted')?.args[1] as string
    t.view.scroll.top = 650
    t.lifecycle.recordScroll()

    t.browser.held.add('/library')
    t.visit('/library', 'restore', libraryRid)
    await t.settle()
    t.native.cancelVisitWithIdentifier(t.native.calls[0].args[0] as string)
    t.browser.release('/library')
    await t.settle()
    assert.deepEqual(t.names(), ['visitStarted', 'visitRequestStarted'])

    t.visit('/library/1', 'restore', recipeRid)
    await t.settle()
    assert.deepEqual(t.names(), ORDER)
    assert.equal(t.view.scroll.top, 650)
    assert.deepEqual(t.browser.log.slice(-2), ['go -1', 'go 1'])
  })

  it('reports missing restoration IDs without pushing', async () => {
    const t = setup()
    await t.settle()
    t.visit('/library/1', 'advance')
    await t.settle()
    // Alternate paths: a restore to the page already showing becomes a replace in the adapter.
    for (const [path, rid] of [['/library', ''], ['/library/1', 'never-issued']]) {
      t.visit(path, 'restore', rid)
      await t.settle()
      assert.deepEqual(t.names(), ORDER)
      assert.equal(t.browser.stack.length, 2)
      assert.equal((t.lastCompleted()?.restore as { outcome: string } | undefined)?.outcome, 'missing-id')
    }
  })

  it('propagates HTTP and connection failures and never renders them', async () => {
    const t = setup()
    await t.settle()
    t.browser.failing.set('/library/5', 500)
    t.visit('/library/5', 'advance')
    await t.settle()
    assert.deepEqual(t.names(), ['visitStarted', 'visitRequestStarted', 'visitRequestFailedWithStatusCode', 'visitRequestFinished'])
    assert.deepEqual(t.call('visitRequestFailedWithStatusCode')?.args.slice(2), [false, 500])

    t.browser.failing.set('/library/6', 0)
    t.visit('/library/6', 'advance')
    await t.settle()
    assert.deepEqual(t.names(), ['visitStarted', 'visitRequestStarted', 'visitRequestFailedWithNonHttpStatusCode', 'visitRequestFinished'])
  })

  it('scrolls to a same-page anchor without a visit', async () => {
    const t = setup()
    await t.settle()
    t.native.calls.length = 0
    t.lifecycle.followLink(new URL('/library#tags', ORIGIN))
    assert.deepEqual(t.names(), ['visitProposalScrollingToAnchor'])
    assert.deepEqual(t.view.anchors, ['tags'])
    assert.deepEqual(t.browser.log, [])
  })

  it('refreshes the current page by replacing it', async () => {
    const t = setup()
    await t.settle()
    const rid = t.lifecycle.restorationIdentifier()
    t.native.calls.length = 0
    t.lifecycle.followLink(new URL('/library', ORIGIN))
    await t.settle()
    assert.deepEqual(t.names(), ['visitProposalRefreshingPage', ...ORDER])
    assert.deepEqual(t.browser.log, ['replace /library'])
    assert.equal(t.call('visitCompleted')?.args[1], rid)
  })

  it('turns a restore to the current location into a replace, as Turbo does', async () => {
    const t = setup()
    await t.settle()
    t.visit('/library', 'restore', t.lifecycle.restorationIdentifier())
    await t.settle()
    assert.equal(t.native.calls[0].args[2], true, 'isPageRefresh')
    assert.deepEqual(t.browser.log, ['replace /library'])
  })

  it('lets a new visit cancel the one in flight', async () => {
    const t = setup()
    await t.settle()
    t.browser.held.add('/library/1')
    t.visit('/library/1', 'advance')
    const first = t.native.calls[0].args[0]
    t.visit('/library/2', 'advance')
    t.browser.release('/library/1')
    await t.settle()
    assert.deepEqual(t.names(), ORDER)
    assert.notEqual(t.native.calls[0].args[0], first)
    assert.equal(t.browser.current.path, '/library/2')
  })

  it('counts snapshot calls and never claims a cached snapshot', async () => {
    const t = setup()
    await t.settle()
    t.native.cacheSnapshot()
    assert.deepEqual(t.shim.counters, { cacheSnapshot: 1, clearCache: 0 })
    assert.equal(t.native.calls.some((call) => call.name === 'visitStarted' && call.args[1] === true), false)
  })
})
