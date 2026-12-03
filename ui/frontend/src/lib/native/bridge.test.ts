import assert from 'node:assert/strict'
import { afterEach, describe, it, mock } from 'node:test'

import {
  NativeBridgeTimeoutError,
  NoNativeBridgeError,
  emit,
  hasNativeTransport,
  installNativeBridge,
  on,
  post,
  receive,
  send,
  setAdapter,
  supportsComponent,
  type BridgeEnvelope,
} from './bridge.ts'
import { BRIDGE_API_LEVEL } from './bridge-types.ts'

const HREF = 'https://recipes.example/recipe/7'
const ENVELOPE_KEYS = ['id', 'component', 'event', 'data']
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
const globals = globalThis as Record<string, unknown>

function stubWindow(extra: Record<string, unknown> = {}, topLevel = true) {
  const win: Record<string, unknown> = { location: { href: HREF }, ...extra }
  win.top = topLevel ? win : {}
  globals.window = win
  return win
}

// The handlers read `this`, so a transport that detaches postMessage from its owner fails.
function stubIos(postMessage = function (this: { sent: unknown[] }, message: unknown) { this.sent.push(message) }) {
  const sent: BridgeEnvelope[] = []
  stubWindow({ webkit: { messageHandlers: { par: { sent, postMessage } } } })
  return sent
}

function stubAndroid(onMessage: (json: string) => void = () => {}) {
  const sent: string[] = []
  stubWindow({ ParBridge: { sent, postMessage(this: { sent: string[] }, json: string) { this.sent.push(json); onMessage(json) } } })
  return sent
}

function stubUserAgent(userAgent: string) {
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent }, configurable: true, writable: true })
}

function stubBridgeAttribute(value: string | null) {
  globals.document = { documentElement: { getAttribute: (name: string) => (name === 'data-bridge-components' ? value : null) } }
}

const reply = (message: BridgeEnvelope, data: Record<string, unknown> = { ok: true }) =>
  ({ id: message.id, component: message.component, event: message.event, data })

afterEach(() => {
  setAdapter(null)
  mock.restoreAll()
  mock.timers.reset()
  delete globals.window
  delete globals.document
  delete globals.reportError
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
})

describe('outgoing messages', () => {
  it('posts an object on iOS and JSON on Android, with metadata in data and no top-level v', () => {
    const ios = stubIos()
    const data = { scope: 'list', metadata: 'caller value' }
    assert.equal(post('app', 'refresh', data), true)
    assert.deepEqual(data, { scope: 'list', metadata: 'caller value' })
    assert.deepEqual(Object.keys(ios[0]), ENVELOPE_KEYS)
    assert.deepEqual(ios[0].data, { scope: 'list', metadata: { url: HREF, v: BRIDGE_API_LEVEL } })

    const android = stubAndroid()
    assert.equal(post('app', 'auth.expired', {}), true)
    const parsed = JSON.parse(android[0])
    assert.deepEqual(Object.keys(parsed), ENVELOPE_KEYS)
    assert.equal(parsed.event, 'auth.expired')
    const [prefix, counter] = ios[0].id.split('-')
    assert.match(prefix, /^[0-9a-f]{16}$/)
    assert.equal(parsed.id, `${prefix}-${Number(counter) + 1}`)
  })

  it('reports no handler without queueing; post returns false and send rejects on any failure', async () => {
    stubWindow()
    assert.equal(hasNativeTransport(), false)
    assert.equal(post('app', 'refresh', {}), false)
    await assert.rejects(send('app', 'refresh', {}), NoNativeBridgeError)
    assert.equal(new NoNativeBridgeError().message, 'No native bridge handler is available')
    assert.equal(new NoNativeBridgeError('gone').message, 'gone')

    stubAndroid()
    const cyclic: Record<string, unknown> = {}
    cyclic.self = cyclic
    assert.equal(post('app', 'refresh', cyclic), false)
    await assert.rejects(send('app', 'refresh', cyclic), TypeError)

    const getter = Object.defineProperty({}, 'boom', {
      enumerable: true,
      get: () => {
        throw new Error('getter')
      },
    })
    assert.equal(post('app', 'refresh', getter), false)
    await assert.rejects(send('app', 'refresh', getter), /getter/)

    setAdapter({
      isAvailable: () => {
        throw new Error('probe')
      },
      send() {},
    })
    assert.equal(post('app', 'refresh', {}), false)
    await assert.rejects(send('app', 'refresh', {}), /probe/)

    setAdapter({ isAvailable: () => true, send() {} })
    delete stubWindow().location
    assert.equal(post('app', 'refresh', {}), false)
    await assert.rejects(send('app', 'refresh', {}), TypeError)
  })

  it('refuses inside an iframe, for the built-in and a custom adapter', async () => {
    const custom = { isAvailable: mock.fn(() => true), send: mock.fn() }
    const handler = mock.fn()
    stubWindow({ webkit: { messageHandlers: { par: { postMessage: handler } } } }, false)
    for (const active of [null, custom]) {
      setAdapter(active)
      assert.equal(hasNativeTransport(), false)
      assert.equal(post('app', 'refresh', {}), false)
      await assert.rejects(send('app', 'refresh', {}), NoNativeBridgeError)
    }
    assert.equal(custom.isAvailable.mock.callCount() + custom.send.mock.callCount() + handler.mock.callCount(), 0)
  })

  it('uses a replacement adapter until it is cleared', () => {
    const ios = stubIos()
    const custom = { isAvailable: () => true, send: mock.fn() }
    setAdapter(custom)
    post('app', 'back', {})
    setAdapter(null)
    post('app', 'back', {})
    assert.equal(custom.send.mock.callCount(), 1)
    assert.equal(ios.length, 1)
  })

  it('installs receive and emit before any handler exists, only in the top document', () => {
    const win = stubWindow()
    installNativeBridge()
    assert.deepEqual(win.__par, { receive, emit })
    const frame = stubWindow({}, false)
    installNativeBridge()
    assert.equal(frame.__par, undefined)
  })
})

describe('supportsComponent', () => {
  it('trusts an explicit list, even an empty one, and rejects unknown names', () => {
    stubUserAgent('X PickARecipeApp/1 (ios; bridge 5)')
    stubIos()
    setAdapter({ supportedComponents: ['toast', 'nope'], isAvailable: () => true, send() {} })
    assert.deepEqual(['toast', 'page', 'nope'].map(supportsComponent), [true, false, false])
    setAdapter({ supportedComponents: [], isAvailable: () => true, send() {} })
    assert.equal(supportsComponent('toast'), false)

    setAdapter(null)
    stubBridgeAttribute('toast  page')
    assert.deepEqual(['page', 'badges'].map(supportsComponent), [true, false])
    stubBridgeAttribute('')
    assert.equal(supportsComponent('toast'), false)
  })

  it('says no without a transport or inside an iframe, whatever is declared', () => {
    stubUserAgent('X PickARecipeApp/1 (ios; bridge 1)')
    stubBridgeAttribute('toast')
    stubWindow()
    assert.equal(supportsComponent('toast'), false)
    stubWindow({ webkit: { messageHandlers: { par: { postMessage() {} } } } }, false)
    setAdapter({ supportedComponents: ['toast'], isAvailable: () => true, send() {} })
    assert.equal(supportsComponent('toast'), false)
  })

  it('falls back from a custom adapter without a list to the attribute, then the UA level', () => {
    stubUserAgent('X PickARecipeApp/1 (ios; bridge 1)')
    stubWindow()
    setAdapter({ isAvailable: () => true, send() {} })
    stubBridgeAttribute('page')
    assert.deepEqual(['page', 'toast'].map(supportsComponent), [true, false])
    stubBridgeAttribute(null)
    assert.deepEqual(['page', 'toast'].map(supportsComponent), [true, true])
  })

  it('falls back to the UA bridge level only when nothing is declared', () => {
    stubBridgeAttribute(null)
    stubIos()
    for (const [ua, expected] of [
      ['Mozilla/5.0', false],
      ['X PickARecipeApp/1 (android; bridge 0)', false],
      ['X PickARecipeApp/1 (android; bridge 1)', true],
      ['X PickARecipeApp/1 (android; bridge 4)', true],
      ['X PickARecipeApp/1 (android; bridge 99999999999999999999)', false],
    ] as const) {
      stubUserAgent(ua)
      assert.equal(supportsComponent('clipboard'), expected, ua)
      assert.equal(supportsComponent('nope'), false)
    }
  })

  it("needs the component's since level, even when the app declares it", () => {
    stubBridgeAttribute(null)
    stubIos()
    stubUserAgent('X PickARecipeApp/1 (android; bridge 1)')
    assert.deepEqual(['toast', 'alert', 'menu', 'select', 'theme'].map(supportsComponent), [true, false, false, false, false])
    stubBridgeAttribute('toast alert')
    assert.deepEqual(['toast', 'alert'].map(supportsComponent), [true, false])
    stubUserAgent('X PickARecipeApp/1 (android; bridge 2)')
    assert.deepEqual(['toast', 'alert', 'menu'].map(supportsComponent), [true, true, false])
    stubUserAgent('Mozilla/5.0')
    assert.equal(supportsComponent('toast'), false)
  })
})

describe('replies', () => {
  it('correlates out-of-order replies, as objects or JSON, including one sent synchronously', async () => {
    const ios = stubIos()
    const first = send('app', 'refresh', {})
    const second = send('app', 'overlayState', { open: true })
    receive(JSON.stringify(reply(ios[1], { open: true })))
    receive(reply(ios[0], { done: 1 }))
    assert.deepEqual(await Promise.all([first, second]), [{ done: 1 }, { open: true }])

    stubAndroid((json) => receive(reply(JSON.parse(json), { immediate: true })))
    assert.deepEqual(await send('app', 'refreshDone', {}), { immediate: true })
  })

  it('times out after 5 s and ignores late and duplicate replies', async () => {
    mock.timers.enable({ apis: ['setTimeout'] })
    const ios = stubIos()
    const late = send('app', 'refresh', {})
    mock.timers.tick(4999)
    const answered = send('app', 'back', {})
    receive(reply(ios[1], { n: 1 }))
    receive(reply(ios[1], { n: 2 }))
    assert.deepEqual(await answered, { n: 1 })
    mock.timers.tick(1)
    await assert.rejects(late, NativeBridgeTimeoutError)
    receive(reply(ios[0]))
  })

  it('takes a per-call timeout and rejects an invalid one without posting', async () => {
    mock.timers.enable({ apis: ['setTimeout'] })
    const ios = stubIos()
    const patient = send('alert', 'confirm', { title: 't', confirmLabel: 'y', cancelLabel: 'n', destructive: false }, { timeoutMs: 60_000 })
    const usual = send('app', 'refresh', {}, {})
    mock.timers.tick(5000)
    await assert.rejects(usual, NativeBridgeTimeoutError)
    receive(reply(ios[0], { confirmed: true }))
    assert.deepEqual(await patient, { confirmed: true })

    const late = send('app', 'refresh', {}, { timeoutMs: 60_000 })
    mock.timers.tick(60_000)
    await assert.rejects(late, /within 60000 ms/)
    for (const timeoutMs of [0, -1, 1.5, Number.NaN, Infinity, 2 ** 31]) {
      await assert.rejects(send('app', 'refresh', {}, { timeoutMs }), RangeError)
    }
    assert.equal(ios.length, 3)
  })

  it('cleans up after a synchronous send failure, and post schedules no timer', async () => {
    const setTimer = mock.method(globalThis, 'setTimeout')
    const clearTimer = mock.method(globalThis, 'clearTimeout')
    stubIos(() => {
      throw new Error('handler gone')
    })
    await assert.rejects(send('app', 'refresh', {}), /handler gone/)
    assert.equal(setTimer.mock.callCount(), 1)
    assert.equal(clearTimer.mock.calls[0].arguments[0], setTimer.mock.calls[0].result)
    stubIos()
    post('app', 'refresh', {})
    assert.equal(setTimer.mock.callCount(), 1)
  })

  it('drops invalid replies without consuming the pending request or notifying listeners', async () => {
    const ios = stubIos()
    const listener = mock.fn()
    const off = on('refresh', listener)
    const answer = send('app', 'refresh', {})
    const valid = reply(ios[0], { fine: true })
    for (const bad of [
      '{not json',
      null,
      [],
      { ...valid, id: 'unknown' },
      { ...valid, id: `0000000000000000-${valid.id.split('-')[1]}` },
      { ...valid, id: Number(valid.id.split('-')[1]) },
      { ...valid, component: 'nope' },
      { ...valid, event: 'nope' },
      { ...valid, event: 'back' },
      { ...valid, data: 'text' },
      { ...valid, data: [] },
    ]) {
      receive(bad)
    }
    receive(valid)
    assert.deepEqual(await answer, { fine: true })
    assert.equal(listener.mock.callCount(), 0)
    off()
  })
})

describe('emit and on', () => {
  it('delivers known app events with record data until unsubscribed', () => {
    const listener = mock.fn()
    const off = on('auth.expired', listener)
    emit('auth.expired', { reason: 'session' })
    emit('auth.expired', 'text')
    emit('nope', {})
    emit('toast', {})
    off()
    emit('auth.expired', {})
    assert.deepEqual(listener.mock.calls.map((call) => call.arguments[0]), [{ reason: 'session' }])
  })

  it('treats missing data as {} but drops present non-object data', () => {
    const listener = mock.fn()
    const off = on('back', listener)
    emit('back')
    for (const bad of [null, 'text', 1, []]) emit('back', bad)
    off()
    assert.deepEqual(listener.mock.calls.map((call) => call.arguments[0]), [{}])
  })

  it('reports a throwing listener and still runs the next one', () => {
    const reported = mock.fn()
    globals.reportError = reported
    const failure = new Error('listener')
    const second = mock.fn()
    const offFirst = on('refresh', () => {
      throw failure
    })
    const offSecond = on('refresh', second)
    assert.doesNotThrow(() => emit('refresh', {}))
    offFirst()
    offSecond()
    assert.equal(second.mock.callCount(), 1)
    assert.deepEqual(reported.mock.calls.map((call) => call.arguments[0]), [failure])
  })
})

describe('call types', () => {
  type Accepts<T> = T extends Parameters<typeof send> ? true : false
  it('accept contract pairs and reject unknown components or mismatched events', () => {
    const checks: [
      Accepts<['app', 'auth.expired', { reason: string }]>,
      Accepts<['nope', 'auth.expired', object]>,
      Accepts<['toast', 'auth.expired', object]>,
    ] = [true, false, false]
    assert.deepEqual(checks, [true, false, false])
  })
})
