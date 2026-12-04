import assert from 'node:assert/strict'
import { afterEach, describe, it, mock } from 'node:test'

import { receive, setAdapter, type BridgeEnvelope } from './native/bridge.ts'
import { PlatformError, platform } from './platform.ts'

const HREF = 'https://recipes.example/library/7'
const APP_UA = 'X PickARecipeApp/1 (android; bridge 1)'
const globals = globalThis as Record<string, unknown>
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')

type DomState = { active: FakeElement | null; copied: string[]; hosts: (FakeElement | null)[]; created: FakeElement[]; restored: string[] }

class FakeElement {
  tag: string
  role: string | null
  state: DomState
  value = ''
  href = ''
  download = ''
  rel = ''
  selected = ''
  clicks = 0
  style = { cssText: '', display: '' }
  children: FakeElement[] = []
  parent: FakeElement | null = null

  constructor(tag: string, state: DomState, role: string | null = null) {
    this.tag = tag
    this.state = state
    this.role = role
  }

  setAttribute() {}
  appendChild(child: FakeElement) {
    child.parent = this
    this.children.push(child)
  }
  remove() {
    if (this.parent) this.parent.children = this.parent.children.filter((child) => child !== this)
    this.parent = null
  }
  closest(selector: string): FakeElement | null {
    const matches = this.role !== null && selector.split(',').some((part) => part.trim() === `[role="${this.role}"]`)
    return matches ? this : (this.parent?.closest(selector) ?? null)
  }
  focus = () => void (this.state.active = this)
  select = () => void (this.selected = this.value)
  setSelectionRange = (start: number, end: number) => void (this.selected = this.value.slice(start, end))
  click = () => void this.clicks++
}

function stubDom(execCommand: () => boolean = () => true) {
  const state: DomState = { active: null, copied: [], hosts: [], created: [], restored: [] }
  const body = new FakeElement('body', state)
  state.active = body
  globals.document = {
    body,
    get activeElement() {
      return state.active
    },
    getSelection: () => ({
      rangeCount: 1,
      getRangeAt: () => 'saved range',
      removeAllRanges: () => (state.restored = []),
      addRange: (range: string) => state.restored.push(range),
    }),
    createElement(tag: string) {
      const el = new FakeElement(tag, state)
      state.created.push(el)
      return el
    },
    execCommand() {
      state.copied.push(state.active?.selected ?? '')
      state.hosts.push(state.active?.parent ?? null)
      return execCommand()
    },
  }
  return { state, body }
}

function stubEnv({ ua = 'Mozilla/5.0', clipboard, open, nav = {} }: { ua?: string; clipboard?: unknown; open?: unknown; nav?: Record<string, unknown> } = {}) {
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent: ua, clipboard, ...nav }, configurable: true, writable: true })
  const win: Record<string, unknown> = { location: { href: HREF }, open }
  win.top = win
  globals.window = win
}

/** App mode with a fake shell; `respond` returns the reply data, or undefined to stay silent. */
function stubApp(components: string[], respond: (message: BridgeEnvelope) => Record<string, unknown> | undefined = () => ({ ok: true }), env = {}) {
  stubEnv({ ua: APP_UA, ...env })
  const sent: BridgeEnvelope[] = []
  setAdapter({
    supportedComponents: components,
    isAvailable: () => true,
    send(message) {
      sent.push(message)
      const data = respond(message)
      if (data) queueMicrotask(() => receive({ id: message.id, component: message.component, event: message.event, data }))
    },
  })
  return sent
}

const writer = (result: 'ok' | 'reject' = 'ok') => mock.fn(async (text: string) => {
  if (result === 'reject') throw new Error(`denied ${text.length}`)
})
const code = (expected: string) => (error: unknown) => error instanceof PlatformError && error.code === expected

afterEach(() => {
  setAdapter(null)
  mock.restoreAll()
  mock.timers.reset()
  delete globals.window
  delete globals.document
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
})

describe('dispatch', () => {
  it('copies in the browser and never touches the bridge', async () => {
    const writeText = writer()
    stubEnv({ clipboard: { writeText } })
    const send = mock.fn()
    setAdapter({ supportedComponents: ['share'], isAvailable: () => true, send })
    assert.equal(await platform.share({ url: '/shared/abc', title: 'Soup' }), 'copied')
    assert.deepEqual(writeText.mock.calls[0].arguments, ['https://recipes.example/shared/abc'])
    assert.equal(send.mock.callCount(), 0)
  })

  it('opens the native sheet on a matching ok reply and reports refusals as share failures', async () => {
    const writeText = writer()
    const sent = stubApp(['share'], () => ({ ok: true }), { clipboard: { writeText } })
    assert.equal(await platform.share({ url: '/shared/abc', title: 'Soup' }), 'opened')
    assert.deepEqual({ ...sent[0].data, metadata: undefined }, { url: 'https://recipes.example/shared/abc', title: 'Soup', metadata: undefined })
    for (const data of [{ ok: false }, { ok: 'yes' }, {}]) {
      stubApp(['share'], () => data, { clipboard: { writeText } })
      await assert.rejects(platform.share({ url: HREF }), code('shareFailed'))
    }
    assert.equal(writeText.mock.callCount(), 0)
  })

  it('reports a refused native copy or save as that failure', async () => {
    stubApp(['clipboard', 'download'], () => ({ ok: false }))
    await assert.rejects(platform.clipboard.write('x'), code('copyFailed'))
    await assert.rejects(platform.download({ url: '/api/kitchen/export' }), code('downloadFailed'))
  })

  it('uses native copy when the share sheet is missing, and the browser when the shell is silent for 5 s', async () => {
    const sent = stubApp(['clipboard'])
    assert.equal(await platform.share({ url: HREF }), 'copied')
    assert.deepEqual([sent[0].component, sent[0].event, sent[0].data.text], ['clipboard', 'write', HREF])

    mock.timers.enable({ apis: ['setTimeout'] })
    const writeText = writer()
    stubApp(['share'], () => undefined, { clipboard: { writeText } })
    const shared = platform.share({ url: HREF })
    mock.timers.tick(5000)
    assert.equal(await shared, 'copied')
    assert.equal(writeText.mock.callCount(), 1)
  })
})

describe('clipboard', () => {
  it('falls back to execCommand inside the open dialog, then restores focus and selection', async () => {
    stubEnv({ clipboard: { writeText: writer('reject') } })
    const { state, body } = stubDom()
    const dialog = new FakeElement('div', state, 'dialog')
    const button = new FakeElement('button', state)
    body.appendChild(dialog)
    dialog.appendChild(button)
    button.focus()
    await platform.clipboard.write('webcal secret')
    assert.deepEqual(state.copied, ['webcal secret'])
    assert.deepEqual(state.hosts, [dialog])
    assert.equal(state.created[0].tag, 'textarea')
    assert.equal(state.created[0].parent, null)
    assert.deepEqual(dialog.children, [button])
    assert.equal(state.active, button)
    assert.deepEqual(state.restored, ['saved range'])
  })

  it('rejects when execCommand returns false or throws, or nothing can copy', async () => {
    stubEnv()
    stubDom(() => false)
    await assert.rejects(platform.clipboard.write('x'), code('copyFailed'))
    stubDom(() => {
      throw new Error('blocked')
    })
    await assert.rejects(platform.clipboard.write('x'), code('copyFailed'))
    delete globals.document
    await assert.rejects(platform.clipboard.write('x'), code('copyFailed'))
  })
})

describe('urls and downloads', () => {
  it('shares text through the app sheet with the link after it', async () => {
    const sent = stubApp(['share'], () => ({ ok: true }))
    assert.equal(await platform.shareText({ text: 'Produce:\n- 2 lemons', title: 'Groceries', url: '/shopping' }), 'opened')
    assert.deepEqual({ ...sent[0].data, metadata: undefined }, {
      url: 'https://recipes.example/shopping', text: 'Produce:\n- 2 lemons', title: 'Groceries', metadata: undefined,
    })
  })

  it('shares text with navigator.share in a browser, and copies the text when it is missing or refused', async () => {
    const share = mock.fn(async () => {})
    stubEnv({ nav: { share } })
    assert.equal(await platform.shareText({ text: 'list', title: 'Groceries', url: '/shopping' }), 'opened')
    assert.deepEqual(share.mock.calls[0].arguments, [{ text: 'list', title: 'Groceries' }])

    const abort = mock.fn(async () => { throw Object.assign(new Error('cancel'), { name: 'AbortError' }) })
    stubEnv({ nav: { share: abort } })
    assert.equal(await platform.shareText({ text: 'list', url: '/shopping' }), 'cancelled')

    const writeText = writer()
    const denied = mock.fn(async () => { throw Object.assign(new Error('no'), { name: 'NotAllowedError' }) })
    stubEnv({ clipboard: { writeText }, nav: { share: denied } })
    assert.equal(await platform.shareText({ text: 'list', url: '/shopping' }), 'copied')
    stubEnv({ clipboard: { writeText } })
    assert.equal(await platform.shareText({ text: 'list', url: '/shopping' }), 'copied')
    assert.deepEqual(writeText.mock.calls.map((c) => c.arguments[0]), ['list', 'list'])
  })

  it('shares only http(s) links', async () => {
    stubEnv({ clipboard: { writeText: writer() } })
    for (const bad of ['javascript:alert(1)', 'ftp://x.example/a', 'http://[bad']) await assert.rejects(platform.share({ url: bad }), code('invalidUrl'))
  })

  it('opens only http(s) links in the app browser', async () => {
    const open = mock.fn()
    const sent = stubApp(['browser'], () => ({ ok: true }), { open })
    for (const bad of ['javascript:alert(1)', 'mailto:a@b.example', 'http://[bad']) await assert.rejects(platform.openExternal(bad), code('invalidUrl'))
    await platform.openExternal('https://huggingface.co/settings/tokens')
    assert.deepEqual(sent.map((m) => [m.component, m.event, m.data.url]), [['browser', 'open', 'https://huggingface.co/settings/tokens']])
    stubApp(['browser'], () => ({ ok: false }), { open })
    await assert.rejects(platform.openExternal(HREF), code('openFailed'))
    assert.equal(open.mock.callCount(), 0)
  })

  it('never calls window.open without the app browser, in the app or the browser', async () => {
    const open = mock.fn(() => ({ opener: null }))
    const sent = stubApp(['clipboard', 'share', 'download'], undefined, { open })
    await assert.rejects(platform.openExternal(HREF), code('openFailed'))
    assert.deepEqual(sent, [])

    mock.timers.enable({ apis: ['setTimeout'] })
    stubApp(['browser'], () => undefined, { open })
    const silent = platform.openExternal(HREF)
    mock.timers.tick(5000)
    await assert.rejects(silent, code('openFailed'))

    stubEnv({ open })
    await assert.rejects(platform.openExternal(HREF), code('openFailed'))
    assert.equal(open.mock.callCount(), 0)
  })

  it('gives native only exact same-origin urls without credentials', async () => {
    const sent = stubApp(['download'])
    await platform.download({ url: '/api/kitchen/export' })
    assert.equal(sent[0].data.url, 'https://recipes.example/api/kitchen/export')
    for (const bad of ['http://recipes.example/x', 'https://recipes.example:8443/x', 'https://evil.example/x', 'https://u:p@recipes.example/x', 'blob:https://recipes.example/1']) {
      await assert.rejects(platform.download({ url: bad }), code('invalidUrl'))
    }
    assert.equal(sent.length, 1)
  })

  it('requires exactly one inline payload with a name and type', async () => {
    stubEnv()
    const bad = [
      {},
      { bytes: new Uint8Array(1), base64: 'AA==', filename: 'a', mimeType: 'b' },
      { url: '/x', filename: 'a' },
      { base64: 'AA==', filename: '', mimeType: 'b' },
    ]
    for (const input of bad) await assert.rejects(platform.download(input as Parameters<typeof platform.download>[0]), TypeError)
  })

  it('sends bytes as base64 to native, errors in an app without it, and saves a revoked blob in the browser', async () => {
    const input = { bytes: new Uint8Array([104, 105]), filename: 'settings.json', mimeType: 'application/json' }
    const sent = stubApp(['download'])
    await platform.download(input)
    assert.deepEqual({ ...sent[0].data, metadata: undefined }, { base64: 'aGk=', filename: 'settings.json', mimeType: 'application/json', metadata: undefined })
    stubApp([])
    await assert.rejects(platform.download(input), code('downloadFailed'))

    stubEnv()
    const { state } = stubDom()
    const created = mock.method(URL, 'createObjectURL', () => 'blob:https://recipes.example/1')
    const revoked = mock.method(URL, 'revokeObjectURL', () => {})
    await platform.download({ base64: 'aGk=', filename: 'b.json', mimeType: 'application/json' })
    const anchor = state.created[0]
    assert.deepEqual([anchor.href, anchor.download, anchor.clicks, anchor.parent], ['blob:https://recipes.example/1', 'b.json', 1, null])
    assert.equal(await (created.mock.calls[0].arguments[0] as Blob).text(), 'hi')
    assert.deepEqual(revoked.mock.calls[0].arguments, ['blob:https://recipes.example/1'])
  })
})

describe('wake lock', () => {
  const leaseCalls = (sent: BridgeEnvelope[]) => sent.map((m) => [m.component, m.event, m.data.enabled, m.data.leaseId])

  it('takes a native lease without navigator.wakeLock (plain HTTP) and releases only its own lease, once', async () => {
    const sent = stubApp(['wakeLock'])
    assert.equal(platform.wakeLock.isSupported(), true)
    const first = await platform.wakeLock.acquire()
    const second = await platform.wakeLock.acquire()
    const [a, b] = sent.map((m) => m.data.leaseId)
    assert.notEqual(a, b)
    await first()
    await first()
    assert.deepEqual(leaseCalls(sent), [['wakeLock', 'set', true, a], ['wakeLock', 'set', true, b], ['wakeLock', 'set', false, a]])
    await second()
    assert.deepEqual(leaseCalls(sent).at(-1), ['wakeLock', 'set', false, b])
  })

  it('lets an acquire that resolves late release its own lease, not a newer one', async () => {
    const replies: (() => void)[] = []
    const sent = stubApp(['wakeLock'], (m) => {
      if (m.data.enabled === true && replies.length === 0) {
        replies.push(() => receive({ id: m.id, component: m.component, event: m.event, data: { ok: true } }))
        return undefined
      }
      return { ok: true }
    })
    const late = platform.wakeLock.acquire()
    const fresh = await platform.wakeLock.acquire()
    replies[0]()
    const lateRelease = await late
    await lateRelease()
    const [old, current] = sent.map((m) => m.data.leaseId)
    assert.deepEqual(leaseCalls(sent).slice(2), [['wakeLock', 'set', false, old]])
    await fresh()
    assert.deepEqual(leaseCalls(sent).at(-1), ['wakeLock', 'set', false, current])
  })

  it('rejects on a refusal, a malformed reply, a silent app or no wake lock, and releases a lease the app may hold', async () => {
    for (const reply of [{ ok: false }, { ok: 'yes' }]) {
      const refused = stubApp(['wakeLock'], (m) => (m.data.enabled ? reply : { ok: true }))
      await assert.rejects(platform.wakeLock.acquire(), code('wakeLockFailed'))
      assert.deepEqual(leaseCalls(refused).map((c) => c[2]), [true, false])
      assert.equal(refused[0].data.leaseId, refused[1].data.leaseId)
    }

    mock.timers.enable({ apis: ['setTimeout'] })
    const silent = stubApp(['wakeLock'], () => undefined)
    const acquiring = platform.wakeLock.acquire()
    mock.timers.tick(5000)
    await assert.rejects(acquiring, code('wakeLockFailed'))
    assert.deepEqual(leaseCalls(silent).map((c) => c[2]), [true, false])
    assert.equal(silent[0].data.leaseId, silent[1].data.leaseId)

    stubEnv()
    assert.equal(platform.wakeLock.isSupported(), false)
    await assert.rejects(platform.wakeLock.acquire(), code('wakeLockFailed'))
  })

  it('holds a browser sentinel, releases it once and reports a system release', async () => {
    const sentinel = Object.assign(new EventTarget(), {
      released: false,
      release: mock.fn(async (): Promise<void> => {
        sentinel.released = true
        sentinel.dispatchEvent(new Event('release'))
      }),
    })
    stubEnv({ nav: { wakeLock: { request: async (type: string) => (type === 'screen' ? sentinel : null) } } })
    assert.equal(platform.wakeLock.isSupported(), true)
    const onRelease = mock.fn()
    const release = await platform.wakeLock.acquire(onRelease)
    await release()
    await release()
    assert.equal(sentinel.release.mock.callCount(), 1)
    assert.equal(onRelease.mock.callCount(), 1)
  })
})

describe('haptic', () => {
  it('vibrates a pattern per style in the browser', async () => {
    const vibrate = mock.fn((pattern: number | number[]) => pattern !== 0)
    stubEnv({ nav: { vibrate } })
    assert.equal(await platform.haptic.play('warning'), true)
    assert.equal(await platform.haptic.play('light'), true)
    assert.equal(await platform.haptic.play('error'), true)
    assert.deepEqual(vibrate.mock.calls.map((c) => c.arguments[0]), [[300, 150, 300], 10, [60, 40, 60, 40, 60]])
    stubEnv()
    assert.equal(await platform.haptic.play('success'), false)
  })

  it('posts to the app and never waits for a reply', async () => {
    const vibrate = mock.fn(() => true)
    const sent = stubApp(['haptic'], () => undefined, { nav: { vibrate } })
    assert.equal(await platform.haptic.play('selection'), true)
    assert.deepEqual(sent.map((m) => [m.component, m.event, m.data.style]), [['haptic', 'play', 'selection']])
    assert.equal(vibrate.mock.callCount(), 0)
  })
})
