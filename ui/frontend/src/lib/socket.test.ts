import assert from 'node:assert/strict'
import { afterEach, beforeEach, describe, it, mock, type TestContext } from 'node:test'

import { emit } from './native/bridge.ts'
import {
  HIDDEN_IDLE_MS,
  RESUME_FOLD_MS,
  getSocket,
  installSocketLifecycle,
  joinJobRoom,
  setSocketFactory,
  type PickARecipeSocket,
} from './socket.ts'

const APP_UA = 'X PickARecipeApp/1 (android; bridge 1)'
const PREFIXES = [['jobs'], ['job'], ['pending-uploads'], ['tasks']]
const globals = globalThis as Record<string, unknown>
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')

type Listener = (...args: unknown[]) => void

class FakeSocket {
  connected: boolean
  active: boolean
  connects = 0
  disconnects = 0
  emitted: unknown[][] = []
  listeners = new Map<string, Set<Listener>>()

  constructor(autoConnect: boolean) {
    this.connected = autoConnect
    this.active = autoConnect
  }

  on(event: string, listener: Listener) {
    this.listeners.set(event, (this.listeners.get(event) ?? new Set()).add(listener))
    return this
  }
  off(event: string, listener: Listener) {
    this.listeners.get(event)?.delete(listener)
    return this
  }
  emit(...args: unknown[]) {
    this.emitted.push(args)
    return this
  }
  connect() {
    this.connects++
    this.active = true
    return this
  }
  disconnect() {
    this.disconnects++
    this.active = false
    this.connected = false
    return this
  }
  fire(event: string, ...args: unknown[]) {
    if (event === 'connect') this.connected = true
    for (const listener of [...(this.listeners.get(event) ?? [])]) listener(...args)
  }
  count(event: string) {
    return this.listeners.get(event)?.size ?? 0
  }
}

const asSocket = (fake: FakeSocket) => fake as unknown as PickARecipeSocket

let visibility: 'visible' | 'hidden'
let visibilityListeners: Set<() => void>
let made: FakeSocket[]

function setVisibility(next: 'visible' | 'hidden') {
  visibility = next
  for (const listener of [...visibilityListeners]) listener()
}

function setUserAgent(userAgent: string) {
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent }, configurable: true })
}

function install(t: TestContext, initial: 'visible' | 'hidden' = 'visible') {
  visibility = initial
  const invalidated: string[][] = []
  const uninstall = installSocketLifecycle((key) => invalidated.push([...key]))
  t.after(uninstall)
  return { invalidated, uninstall }
}

/** The singleton after the page load's own connect. */
function loaded() {
  getSocket()
  made[0].fire('connect')
  return made[0]
}

beforeEach(() => {
  mock.timers.enable({ apis: ['setTimeout'] })
  visibilityListeners = new Set()
  made = []
  globals.document = {
    get visibilityState() {
      return visibility
    },
    addEventListener: (_: string, listener: () => void) => visibilityListeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => visibilityListeners.delete(listener),
  }
  setUserAgent(APP_UA)
  setSocketFactory(({ autoConnect }) => {
    const fake = new FakeSocket(autoConnect)
    made.push(fake)
    return asSocket(fake)
  })
})

afterEach(() => {
  mock.timers.reset()
  setSocketFactory(null)
  delete globals.document
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
  else delete globals.navigator
})

describe('installSocketLifecycle', () => {
  it('idles after exactly 60 s hidden, not a millisecond sooner', (t) => {
    assert.equal(HIDDEN_IDLE_MS, 60_000)
    loaded()
    install(t)
    setVisibility('hidden')
    mock.timers.tick(HIDDEN_IDLE_MS - 1)
    assert.equal(made[0].disconnects, 0)
    mock.timers.tick(1)
    assert.equal(made[0].disconnects, 1)
    assert.equal(getSocket(), asSocket(made[0]))
    assert.equal(made[0].connects, 0)
  })

  it('starts the grace when installed in a hidden page', (t) => {
    loaded()
    install(t, 'hidden')
    mock.timers.tick(HIDDEN_IDLE_MS)
    assert.equal(made[0].disconnects, 1)
  })

  it('rechecks visibility when the grace runs out', (t) => {
    loaded()
    install(t, 'hidden')
    visibility = 'visible'
    mock.timers.tick(HIDDEN_IDLE_MS)
    assert.equal(made[0].disconnects, 0)
  })

  it('cancels the grace when the page comes back and refetches anyway', (t) => {
    loaded()
    const { invalidated } = install(t)
    setVisibility('hidden')
    mock.timers.tick(HIDDEN_IDLE_MS - 1)
    setVisibility('visible')
    mock.timers.tick(HIDDEN_IDLE_MS * 2)
    assert.equal(made[0].disconnects, 0)
    assert.equal(made[0].connects, 0)
    assert.deepEqual(invalidated, PREFIXES)
  })

  it('never makes a socket just to idle it, and one made while idle waits for the resume', (t) => {
    const { invalidated } = install(t, 'hidden')
    mock.timers.tick(HIDDEN_IDLE_MS)
    assert.equal(made.length, 0)
    getSocket()
    assert.equal(made[0].active, false)
    setVisibility('visible')
    assert.equal(made[0].connects, 1)
    assert.deepEqual(invalidated, PREFIXES)
    made[0].fire('connect')
    assert.deepEqual(invalidated, [...PREFIXES, ...PREFIXES])
  })

  it('folds the page and the app reporting one resume into one reconnect and one refetch', (t) => {
    loaded()
    const { invalidated } = install(t, 'hidden')
    mock.timers.tick(HIDDEN_IDLE_MS)
    setVisibility('visible')
    emit('appResumed', {})
    assert.equal(made[0].connects, 1)
    assert.deepEqual(invalidated, PREFIXES)
    mock.timers.tick(RESUME_FOLD_MS)
    emit('appResumed', {})
    assert.deepEqual(invalidated, [...PREFIXES, ...PREFIXES])
  })

  it('refetches again once the resumed socket is back in its rooms', (t) => {
    const socket = loaded()
    const { invalidated } = install(t, 'hidden')
    mock.timers.tick(HIDDEN_IDLE_MS)
    setVisibility('visible')
    assert.deepEqual(invalidated, PREFIXES)
    socket.fire('connect')
    assert.deepEqual(invalidated, [...PREFIXES, ...PREFIXES])
  })

  it('refetches after a reconnect the engine made on its own', (t) => {
    const socket = loaded()
    const { invalidated } = install(t)
    assert.deepEqual(invalidated, [])
    // A frozen iOS WebView: the socket never went inactive, the engine noticed the dead link and reconnected.
    socket.connected = false
    socket.fire('connect')
    assert.equal(socket.active, true)
    assert.equal(socket.connects, 0)
    assert.deepEqual(invalidated, PREFIXES)
  })

  it('gives a page still hidden at appResumed a fresh 60 s', (t) => {
    loaded()
    const { invalidated } = install(t, 'hidden')
    mock.timers.tick(HIDDEN_IDLE_MS)
    emit('appResumed', {})
    assert.equal(made[0].connects, 1)
    assert.deepEqual(invalidated, PREFIXES)
    mock.timers.tick(HIDDEN_IDLE_MS - 1)
    assert.equal(made[0].disconnects, 1)
    mock.timers.tick(1)
    assert.equal(made[0].disconnects, 2)
  })

  it('stops listening on cleanup and hands back an idle socket', (t) => {
    loaded()
    const { invalidated, uninstall } = install(t, 'hidden')
    mock.timers.tick(HIDDEN_IDLE_MS)
    uninstall()
    assert.equal(made[0].connects, 1)
    assert.equal(visibilityListeners.size, 0)
    setVisibility('hidden')
    emit('appResumed', {})
    made[0].fire('connect')
    mock.timers.tick(HIDDEN_IDLE_MS)
    assert.equal(made[0].disconnects, 1)
    assert.deepEqual(invalidated, [])
  })

  it('cancels a pending grace on cleanup', (t) => {
    loaded()
    const { uninstall } = install(t, 'hidden')
    uninstall()
    mock.timers.tick(HIDDEN_IDLE_MS)
    assert.equal(made[0].disconnects, 0)
  })

  it('in a browser only refetches after a reconnect', (t) => {
    setUserAgent('Mozilla/5.0')
    const socket = loaded()
    const { invalidated } = install(t, 'hidden')
    assert.equal(visibilityListeners.size, 0)
    mock.timers.tick(HIDDEN_IDLE_MS)
    setVisibility('visible')
    emit('appResumed', {})
    assert.equal(socket.disconnects, 0)
    assert.deepEqual(invalidated, [])
    socket.fire('connect')
    assert.deepEqual(invalidated, PREFIXES)
  })
})

describe('joinJobRoom', () => {
  it('waits for the connection, then joins on every connect', () => {
    const fake = new FakeSocket(false)
    let subscribed = 0
    const leave = joinJobRoom(asSocket(fake), 'j1', () => subscribed++)
    assert.deepEqual(fake.emitted, [])
    fake.fire('connect')
    fake.connected = false
    fake.fire('connect')
    assert.deepEqual(fake.emitted, [['subscribe_job', 'j1'], ['subscribe_job', 'j1']])
    fake.fire('subscribed', { job_id: 'other', status: 'running' })
    fake.fire('subscribed', { job_id: 'j1', status: 'running' })
    assert.equal(subscribed, 1)
    leave()
  })

  it('joins at once when connected and leaves only while connected', () => {
    const fake = new FakeSocket(true)
    const leave = joinJobRoom(asSocket(fake), 'j1')
    assert.deepEqual(fake.emitted, [['subscribe_job', 'j1']])
    leave()
    assert.deepEqual(fake.emitted.at(-1), ['unsubscribe_job', 'j1'])
    assert.equal(fake.count('connect'), 0)
    assert.equal(fake.count('subscribed'), 0)

    const offline = new FakeSocket(false)
    joinJobRoom(asSocket(offline), 'j2')()
    assert.deepEqual(offline.emitted, [])
    assert.equal(offline.count('connect'), 0)
  })
})
