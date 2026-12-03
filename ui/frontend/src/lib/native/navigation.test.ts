import assert from 'node:assert/strict'
import { afterEach, beforeEach, describe, it, mock } from 'node:test'

import { emit, setAdapter, type BridgeEnvelope } from './bridge.ts'
import {
  anchorPath, appGoBack, appNavigate, goBackCloser, handleNativeNavigate, installClickInterceptor, installNavigation, isOutside, isPath, leaveModalRoute,
  localPath, modalRouteCloser, planGoBack, previousHistoryPath, recordHistoryEntry, resetHistoryTrail, setBrowserNavigator, shouldIntercept,
} from './navigation.ts'
import { pushOverlay } from './overlay-stack.ts'

const ORIGIN = 'https://recipes.example'
const APP_UA = 'Mozilla/5.0 PickARecipeApp/100 (android; bridge 1)'
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
const globals = globalThis as Record<string, unknown>

let sent: BridgeEnvelope[]
let routed: Array<[string, { replace: boolean }]>
let cleanup: Array<() => void>

const stubUserAgent = (userAgent: string) =>
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent }, configurable: true, writable: true })
const useTransport = (available = true) => setAdapter({ isAvailable: () => available, send: (message) => void sent.push(message) })
const sentOf = (event: string) => sent.filter((m) => m.event === event).map(({ data }) => ({ path: data.path, action: data.action }))

type Fake = { closest(selector: string): Fake | null; getAttribute(name: string): string | null; hasAttribute(name: string): boolean }

function element(tag: string, attrs: Record<string, string> = {}, parent: Fake | null = null): Fake {
  const self: Fake = {
    closest: (sel) => ((sel === 'a[href]' ? tag === 'a' && 'href' in attrs : sel.slice(1, -1) in attrs) ? self : (parent?.closest(sel) ?? null)),
    getAttribute: (name) => attrs[name] ?? null,
    hasAttribute: (name) => name in attrs,
  }
  return self
}

const link = (href: string, attrs: Record<string, string> = {}) => element('span', {}, element('a', { href, ...attrs }))
const click = (target: unknown, extra: Record<string, unknown> = {}) => ({
  target, button: 0, metaKey: false, altKey: false, ctrlKey: false, shiftKey: false, defaultPrevented: false,
  preventDefault() {
    this.defaultPrevented = true
  },
  ...extra,
})

beforeEach(() => {
  sent = []
  routed = []
  const win: Record<string, unknown> = { location: { href: `${ORIGIN}/library?q=soup`, origin: ORIGIN } }
  win.top = win
  globals.window = win
  stubUserAgent(APP_UA)
  useTransport()
  cleanup = [setBrowserNavigator((path, options) => void routed.push([path, options]))]
})

afterEach(() => {
  cleanup.forEach((off) => off())
  setAdapter(null)
  mock.timers.reset()
  delete globals.window
  delete globals.reportError
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
})

describe('inbound navigate', () => {
  it('accepts only local SPA paths, keeping query and hash', () => {
    assert.equal(localPath('/library/7?tab=notes#step-2'), '/library/7?tab=notes#step-2')
    assert.equal(localPath('/apis'), '/apis')
    for (const bad of [undefined, 7, '', 'library', '//evil.example/x', '/\\evil.example', `${ORIGIN}/library`, '/%E0%A4%A',
      '/with space', '/tab\there', '/api', '/api/me', '/auth/login', '/logout', '/socket.io/?EIO=4', '/%61pi/me', '/x/../api/me',
      '/.//evil.example/x', '/..//evil.example', '/%2e//evil.example']) {
      assert.equal(localPath(bad), null, String(bad))
    }
  })

  it('resolves rendered anchor hrefs, refusing other origins', () => {
    assert.equal(anchorPath(`${ORIGIN}/library/7?x=1#y`), '/library/7?x=1#y')
    assert.equal(anchorPath('https://example.com/x'), null)
    assert.equal(anchorPath(`${ORIGIN}/api/me`), null)
  })

  it('routes valid requests directly, never proposing them back, and rejects malformed ones', () => {
    assert.equal(handleNativeNavigate({ path: '/planner?week=2#today' }), true)
    assert.equal(handleNativeNavigate({ path: '/shopping', action: 'replace' }), true)
    for (const bad of [null, 'x', {}, { path: '//evil.example' }, { path: '/api/x' }, { path: '/ok', action: 'push' }, { path: '/ok', action: null }]) {
      assert.equal(handleNativeNavigate(bad), false)
    }
    assert.deepEqual(routed, [['/planner?week=2#today', { replace: false }], ['/shopping', { replace: true }]])
    assert.deepEqual(sent, [])
  })

  it('a navigator cleanup only clears its own registration', () => {
    const later = mock.fn()
    const offLater = setBrowserNavigator(later)
    cleanup[0]()
    assert.equal(handleNativeNavigate({ path: '/tasks' }), true)
    offLater()
    assert.equal(handleNativeNavigate({ path: '/tasks' }), false)
    assert.equal(later.mock.callCount(), 1)
  })
})

describe('going back a screen', () => {
  const back = mock.fn()
  const history = { state: null as unknown, back }
  // React Router's BrowserRouter keeps the entry's index in history.state.idx.
  const visit = (idx: number | null, path: string, type: string) => {
    history.state = idx === null ? null : { usr: null, key: `k${idx}`, idx }
    recordHistoryEntry(path, type)
  }

  beforeEach(() => {
    back.mock.resetCalls()
    history.state = null
    ;(globals.window as Record<string, unknown>).history = history
    resetHistoryTrail()
  })

  it('plans a pop from the pop level, the old advance below it, and back or replace in the browser', () => {
    const accept = isPath('/library/3')
    assert.equal(planGoBack({ bridge: 2, previous: null, accept }), 'pop')
    assert.equal(planGoBack({ bridge: 3, previous: '/library/3', accept }), 'pop')
    assert.equal(planGoBack({ bridge: 1, previous: '/library/3', accept }), 'advance')
    assert.equal(planGoBack({ bridge: Number.NaN, previous: null, accept }), 'advance')
    assert.equal(planGoBack({ bridge: null, previous: '/library/3?servings=2', accept }), 'back')
    assert.equal(planGoBack({ bridge: null, previous: '/library', accept }), 'replace')
    assert.equal(planGoBack({ bridge: null, previous: null, accept }), 'replace')
  })

  it('accepts the expected previous screens', () => {
    assert.equal(isPath('/library/3')('/library/3#notes'), true)
    assert.equal(isPath('/library/3')('/library/3/cook'), false)
    const outside = isOutside('/library/3')
    assert.deepEqual(['/library', '/planner?week=2', '/library/30', '/library/3', '/library/3/cook?servings=2'].map(outside),
      [true, true, true, false, false])
  })

  it('remembers the previous entry across pushes, replaces and pops, and forgets the forward ones on a push', () => {
    visit(0, '/library', 'POP')
    assert.equal(previousHistoryPath(), null)
    visit(1, '/library/3', 'PUSH')
    visit(2, '/library/3/cook', 'PUSH')
    assert.equal(previousHistoryPath(), '/library/3')
    visit(1, '/library/3', 'POP')
    assert.equal(previousHistoryPath(), '/library')
    visit(1, '/library/3?tab=notes', 'REPLACE')
    visit(2, '/library/3/cook', 'POP')
    assert.equal(previousHistoryPath(), '/library/3?tab=notes')
    visit(0, '/library', 'POP')
    visit(1, '/planner', 'PUSH')
    visit(3, '/library/3/cook', 'POP') // past the push, where the dropped entries were
    assert.equal(previousHistoryPath(), null)
    visit(null, '/x', 'POP')
    assert.equal(previousHistoryPath(), null)
  })

  it('does not know the previous entry of a reloaded document', () => {
    visit(4, '/library/3/cook', 'POP')
    assert.equal(previousHistoryPath(), null)
  })

  it('in the browser goes back to an accepted previous entry, else replaces with the fallback', () => {
    stubUserAgent('Mozilla/5.0')
    visit(0, '/library/3', 'POP')
    visit(1, '/library/3/cook?servings=2', 'PUSH')
    appGoBack('/library/3', { accept: isPath('/library/3') })
    assert.equal(back.mock.callCount(), 1)
    assert.deepEqual(routed, [])

    appGoBack('/library', { accept: isOutside('/library/3') })
    assert.equal(back.mock.callCount(), 1)
    assert.deepEqual(routed, [['/library', { replace: true }]])
    assert.deepEqual(sent, [])
  })

  it('in the app proposes a pop from the pop level and an advance below it, without touching history', () => {
    visit(0, '/library/3', 'POP')
    visit(1, '/library/3/cook', 'PUSH')
    appGoBack('/library/3', { accept: isPath('/library/3') })
    stubUserAgent('Mozilla/5.0 PickARecipeApp/100 (android; bridge 2)')
    appGoBack('/library/3', { accept: isPath('/library/3') })
    assert.deepEqual(sentOf('visitProposed'), [{ path: '/library/3', action: 'advance' }, { path: '/library/3', action: 'pop' }])
    assert.equal(back.mock.callCount(), 0)
    assert.deepEqual(routed, [])
  })

  it('a go-back closer leaves only once, in the app and in the browser', () => {
    stubUserAgent('Mozilla/5.0 PickARecipeApp/100 (android; bridge 2)')
    const exit = goBackCloser('/library/3', { accept: isPath('/library/3') })
    exit()
    exit()
    assert.deepEqual(sentOf('visitProposed'), [{ path: '/library/3', action: 'pop' }])

    stubUserAgent('Mozilla/5.0')
    visit(0, '/library/3', 'POP')
    visit(1, '/library/3/cook', 'PUSH')
    const exitBrowser = goBackCloser('/library/3', { accept: isPath('/library/3') })
    exitBrowser()
    exitBrowser()
    assert.equal(back.mock.callCount(), 1)
    assert.deepEqual(routed, [])
  })

  it('falls back to the browser when the app has no transport', () => {
    stubUserAgent('Mozilla/5.0 PickARecipeApp/100 (android; bridge 2)')
    useTransport(false)
    appGoBack('/library', { accept: isOutside('/library/3') })
    assert.deepEqual(sent, [])
    assert.deepEqual(routed, [['/library', { replace: true }]])
  })
})

describe('leaveModalRoute', () => {
  it('proposes the parent as a replace in the app, else goes back or replaces in the browser', () => {
    const back = mock.fn()
    ;(globals.window as Record<string, unknown>).history = { back }
    leaveModalRoute('/library/3', { overBackground: false })
    stubUserAgent('Mozilla/5.0')
    leaveModalRoute('/library/3', { overBackground: true })
    leaveModalRoute('/library/4', { overBackground: false })
    assert.deepEqual(sentOf('visitProposed'), [{ path: '/library/3', action: 'replace' }])
    assert.equal(back.mock.callCount(), 1)
    assert.deepEqual(routed, [['/library/4', { replace: true }]])
  })

  it('proposes a pop from POP_SINCE, so the sheet closes onto the screen under it', () => {
    stubUserAgent('Mozilla/5.0 PickARecipeApp/100 (android; bridge 2)')
    leaveModalRoute('/library/3', { overBackground: false })
    stubUserAgent('Mozilla/5.0 PickARecipeApp/100 (android; bridge 3)')
    leaveModalRoute('/library/4', { overBackground: true })
    assert.deepEqual(sentOf('visitProposed'), [{ path: '/library/3', action: 'pop' }, { path: '/library/4', action: 'pop' }])
    assert.deepEqual(routed, [])
  })

  it('a modal route closer leaves only once', () => {
    const close = modalRouteCloser('/library/3', { overBackground: false })
    close()
    close()
    assert.deepEqual(sentOf('visitProposed'), [{ path: '/library/3', action: 'replace' }])
    const back = mock.fn()
    ;(globals.window as Record<string, unknown>).history = { back }
    stubUserAgent('Mozilla/5.0')
    const closeDialog = modalRouteCloser('/library/3', { overBackground: true })
    closeDialog()
    closeDialog()
    assert.equal(back.mock.callCount(), 1)
  })
})

describe('appNavigate', () => {
  it('routes in the browser, proposes in the app, and falls back without a transport', () => {
    stubUserAgent('Mozilla/5.0')
    appNavigate('/tasks', { replace: true })
    stubUserAgent(APP_UA)
    appNavigate('/library/3?x=1#y')
    appNavigate('/tasks', { replace: true })
    useTransport(false)
    appNavigate('/planner')
    assert.deepEqual(routed, [['/tasks', { replace: true }], ['/planner', { replace: false }]])
    assert.deepEqual(sentOf('visitProposed'), [{ path: '/library/3?x=1#y', action: 'advance' }, { path: '/tasks', action: 'replace' }])
  })

  it('calls onVisitProposed only when the shell took the visit', () => {
    const proposed = mock.fn()
    appNavigate('/library/3', { onVisitProposed: proposed })
    useTransport(false)
    appNavigate('/library/4', { onVisitProposed: proposed })
    stubUserAgent('Mozilla/5.0')
    useTransport()
    appNavigate('/library/5', { onVisitProposed: proposed })
    assert.equal(proposed.mock.callCount(), 1)
    assert.deepEqual(sentOf('visitProposed'), [{ path: '/library/3', action: 'advance' }])
    assert.deepEqual(routed, [['/library/4', { replace: false }], ['/library/5', { replace: false }]])
  })

  it('closes transient menus, not dialogs, after a proposal', () => {
    const menu = mock.fn()
    const dialog = mock.fn()
    cleanup.push(pushOverlay(dialog), pushOverlay(menu, { transient: true }))
    appNavigate('/tasks')
    assert.deepEqual([menu.mock.callCount(), dialog.mock.callCount()], [1, 0])
  })

  it('leaves menus open when no shell received the proposal', () => {
    const menu = mock.fn()
    cleanup.push(pushOverlay(menu, { transient: true }))
    useTransport(false)
    appNavigate('/tasks')
    assert.equal(menu.mock.callCount(), 0)
  })
})

describe('installNavigation', () => {
  it('is inert in the browser', () => {
    stubUserAgent('Mozilla/5.0')
    const invalidate = mock.fn(async () => {})
    const off = installNavigation({ invalidate })
    emit('navigate', { path: '/tasks' })
    emit('refresh', {})
    off()
    assert.deepEqual([routed.length, invalidate.mock.callCount(), sent.length], [0, 0, 0])
  })

  it('routes navigate, closes the top overlay on back, and stops after teardown', () => {
    const close = mock.fn()
    cleanup.push(pushOverlay(close))
    const off = installNavigation({ invalidate: async () => {} })
    emit('navigate', { path: '/tasks', action: 'replace' })
    emit('navigate', { path: '//evil.example' })
    emit('back', {})
    off()
    emit('navigate', { path: '/planner' })
    emit('back', {})
    assert.deepEqual(routed, [['/tasks', { replace: true }]])
    assert.equal(close.mock.callCount(), 1)
    assert.deepEqual(sentOf('visitProposed'), [])
  })

  it('posts refreshDone after invalidation settles, reporting a rejection', async () => {
    mock.timers.enable({ apis: ['setTimeout'] })
    const reported = mock.fn()
    globals.reportError = reported
    const failure = new Error('offline')
    let fail = false
    cleanup.push(installNavigation({ invalidate: () => new Promise((ok, no) => setTimeout(() => (fail ? no(failure) : ok(null)), 1000)) }))
    const done = () => sentOf('refreshDone').length
    emit('refresh', {})
    mock.timers.tick(999)
    await new Promise(setImmediate)
    assert.equal(done(), 0)
    mock.timers.tick(1)
    await new Promise(setImmediate)
    fail = true
    emit('refresh', {})
    mock.timers.tick(1000)
    await new Promise(setImmediate)
    assert.equal(done(), 2)
    assert.deepEqual(reported.mock.calls.map((call) => call.arguments[0]), [failure])
  })
})

describe('click interception', () => {
  it('proposes plain clicks on local anchors and leaves excluded ones alone', () => {
    assert.equal(shouldIntercept(click(link('/library/7?tab=notes'))), '/library/7?tab=notes')
    assert.equal(shouldIntercept(click(link('planner', { target: '_self' }))), '/planner')
    assert.equal(shouldIntercept(click(link(`${ORIGIN}/tasks#top`))), '/tasks#top')
    const excluded = [
      click(link('/tasks'), { defaultPrevented: true }),
      click(link('/tasks'), { button: 1 }),
      ...['metaKey', 'altKey', 'ctrlKey', 'shiftKey'].map((key) => click(link('/tasks'), { [key]: true })),
      click(element('span')),
      click(null),
      ...([['target', '_blank'], ['download', ''], ['data-app-link', '']] as const).map(([name, value]) => click(link('/tasks', { [name]: value }))),
      click(element('a', { href: '/tasks' }, element('div', { 'data-native-ignore': '' }))),
      ...['https://other.example/tasks', 'mailto:chef@example.com', '#step-2', '/library?q=soup#step-2'].map((href) => click(link(href))),
      ...['/api/recipes/1/export', '/auth/login', '/logout', '/socket.io/'].map((href) => click(link(href))),
    ]
    for (const event of excluded) assert.equal(shouldIntercept(event), null)
  })

  it('cancels the click in capture phase only after a successful proposal', () => {
    const added: Array<[string, EventListener, boolean]> = []
    const removed = mock.fn()
    const off = installClickInterceptor({ addEventListener: (...args: [string, EventListener, boolean]) => void added.push(args), removeEventListener: removed } as unknown as Document)
    const [type, listener, capture] = added[0]
    assert.deepEqual([type, capture], ['click', true])
    const handled = click(link('/tasks'))
    listener(handled as unknown as Event)
    useTransport(false)
    const fallback = click(link('/planner'))
    listener(fallback as unknown as Event)
    assert.deepEqual([handled.defaultPrevented, fallback.defaultPrevented], [true, false])
    assert.deepEqual(sentOf('visitProposed'), [{ path: '/tasks', action: 'advance' }])
    off()
    assert.deepEqual(removed.mock.calls[0].arguments, ['click', listener, true])
  })

  it('installs nothing in the browser', () => {
    stubUserAgent('Mozilla/5.0')
    const doc = { addEventListener: mock.fn(), removeEventListener: mock.fn() }
    installClickInterceptor(doc as unknown as Document)()
    assert.equal(doc.addEventListener.mock.callCount() + doc.removeEventListener.mock.callCount(), 0)
  })
})
