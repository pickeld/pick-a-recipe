import assert from 'node:assert/strict'
import { afterEach, describe, it, mock } from 'node:test'

import { emit, receive, setAdapter, type BridgeEnvelope } from './native/bridge.ts'
import { TimerError, createTimerBackend, parseTimerSnapshot, setTimerBackend, timerBackend, type KitchenTimer } from './timer-backend.ts'

const APP_UA = 'X PickARecipeApp/1 (android; bridge 1)'
const globals = globalThis as Record<string, unknown>
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
const flush = () => new Promise((resolve) => setImmediate(resolve))
const code = (expected: string) => (error: unknown) => error instanceof TimerError && error.code === expected

function stubApp(components: string[], { posts = true } = {}) {
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent: APP_UA }, configurable: true, writable: true })
  const win: Record<string, unknown> = { location: { href: 'http://lan.test/' } }
  win.top = win
  globals.window = win
  globals.document = { visibilityState: 'visible' }
  const sent: BridgeEnvelope[] = []
  setAdapter({
    supportedComponents: components,
    isAvailable: () => true,
    send(message) {
      if (!posts) throw new Error('channel closed')
      sent.push(message)
    },
  })
  return sent
}

const reply = (message: BridgeEnvelope, data: Record<string, unknown>) =>
  receive({ id: message.id, component: message.component, event: message.event, data })
const wire = (fields: Record<string, unknown> = {}) => ({ id: 'a', label: 'Pasta', recipe: 'Soup', endsAt: 60_000, duration: 60, done: false, ...fields })
const body = (message: BridgeEnvelope) => [message.component, message.event, { ...message.data, metadata: undefined }]

function watch(backend = createTimerBackend()) {
  const changes = mock.fn()
  const done = mock.fn((timer: KitchenTimer) => timer)
  const errors = mock.fn((error: TimerError) => error.code)
  const off = backend.subscribe(changes, done, errors)
  return { backend, changes, done, errors, off }
}

afterEach(() => {
  setAdapter(null)
  setTimerBackend(null)
  mock.timers.reset()
  delete globals.window
  delete globals.document
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
})

describe('selection', () => {
  it('uses the web clock in a browser or an app without timers, and keeps one backend per document', () => {
    assert.equal(createTimerBackend().ownsAlerts, false)
    stubApp(['haptic', 'wakeLock'])
    assert.equal(createTimerBackend().ownsAlerts, false)
    stubApp(['timers'])
    assert.equal(createTimerBackend().ownsAlerts, true)
    const first = timerBackend()
    stubApp([])
    assert.equal(timerBackend(), first)
  })
})

describe('web backend', () => {
  it('runs today’s transitions on the clock and completes each one once', () => {
    mock.timers.enable({ apis: ['setInterval', 'Date'], now: 0 })
    const { backend, done, off } = watch()
    const id = backend.start(2, 'Eggs', 'Brunch')
    // Keeps the clock ticking after Eggs finishes.
    const rice = backend.start(100, 'Rice')
    mock.timers.tick(1500)
    assert.equal(done.mock.callCount(), 0)
    mock.timers.tick(1000)
    mock.timers.tick(5000)
    assert.deepEqual(done.mock.calls.map((c) => c.arguments[0]), [{ id, label: 'Eggs', recipe: 'Brunch', endsAt: 2000, duration: 2, pausedLeft: null, done: true }])

    backend.togglePause(id)
    assert.equal(backend.getSnapshot()[0].pausedLeft, null)
    backend.addTime(id, 1)
    assert.deepEqual(backend.getSnapshot()[0], { id, label: 'Eggs', recipe: 'Brunch', endsAt: 8500, duration: 2, pausedLeft: null, done: false })
    mock.timers.tick(500)
    backend.togglePause(id)
    backend.addTime(id, 2)
    assert.equal(backend.getSnapshot()[0].pausedLeft, 2500)
    mock.timers.tick(10_000)
    backend.togglePause(id)
    assert.equal(backend.getSnapshot()[0].endsAt, 20_500)
    mock.timers.tick(2500)
    assert.equal(done.mock.callCount(), 2)

    off()
    backend.addTime(id, 1)
    mock.timers.tick(1000)
    assert.equal(done.mock.callCount(), 2)
    backend.remove(id)
    assert.deepEqual(backend.getSnapshot().map((t) => t.id), [rice])
  })
})

describe('native backend', () => {
  it('sends commands as envelopes, keeps no state of its own and alerts nothing', () => {
    mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'], now: 0 })
    const sent = stubApp(['timers'])
    const { backend } = watch()
    const id = backend.start(600, 'Rice')
    backend.togglePause(id)
    backend.addTime(id, 60)
    backend.remove(id)
    assert.deepEqual(sent.map(body), [
      ['timers', 'list', { metadata: undefined }],
      ['timers', 'start', { id, seconds: 600, label: 'Rice', recipe: '', metadata: undefined }],
      ['timers', 'toggle', { id, metadata: undefined }],
      ['timers', 'add', { id, seconds: 60, metadata: undefined }],
      ['timers', 'remove', { id, metadata: undefined }],
    ])
    assert.deepEqual(backend.getSnapshot(), [])
  })

  it('reports a command it cannot post and a failed first sync, without falling back to the web clock', async () => {
    mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'], now: 0 })
    stubApp(['timers'], { posts: false })
    const { backend, errors } = watch()
    assert.throws(() => backend.start(60, 'Rice'), code('commandFailed'))
    assert.throws(() => backend.remove('a'), code('commandFailed'))
    await flush()
    assert.deepEqual(errors.mock.calls.map((c) => c.arguments[0].code), ['syncFailed'])
    mock.timers.tick(60_000)
    assert.deepEqual(backend.getSnapshot(), [])
    assert.equal(backend.ownsAlerts, true)
  })

  it('applies a valid list reply, maps an omitted or null pausedLeft to null and rejects malformed snapshots', async () => {
    mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'], now: 0 })
    const sent = stubApp(['timers'])
    const { backend, errors } = watch()
    const timers = [wire(), wire({ id: 'b', pausedLeft: 3000 }), wire({ id: 'c', done: true, pausedLeft: 5 }), wire({ id: 'd', pausedLeft: null })]
    reply(sent[0], { timers, revision: 1 })
    await flush()
    assert.deepEqual(backend.getSnapshot().map((t) => [t.id, t.pausedLeft]), [['a', null], ['b', 3000], ['c', null], ['d', null]])

    const before = backend.getSnapshot()
    emit('timersChanged', { timers: [wire(), { ...wire(), endsAt: '60000' }], revision: 2 })
    emit('timersChanged', { timers: [wire(), wire({ label: 'Rice' })], revision: 3 })
    assert.equal(backend.getSnapshot(), before)
    assert.deepEqual(errors.mock.calls.map((c) => c.arguments[0].code), ['syncFailed', 'syncFailed'])

    const second = stubApp(['timers'])
    const other = watch()
    reply(second[0], { timers: [wire({ duration: -1 })], revision: 1 })
    await flush()
    assert.deepEqual(other.backend.getSnapshot(), [])
    assert.equal(other.errors.mock.callCount(), 1)
  })

  it('applies only a snapshot newer than the last, and a failed list after a broadcast stays quiet', async () => {
    mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'], now: 0 })
    const sent = stubApp(['timers'])
    const { backend, errors } = watch()
    emit('timersChanged', { timers: [wire({ id: 'fresh' })], revision: 5 })
    reply(sent[0], { timers: [wire({ id: 'stale' })], revision: 4 })
    await flush()
    assert.deepEqual(backend.getSnapshot().map((t) => t.id), ['fresh'])
    emit('timersChanged', { timers: [], revision: 5 })
    assert.deepEqual(backend.getSnapshot().map((t) => t.id), ['fresh'])
    emit('timersChanged', { timers: [], revision: 6 })
    assert.deepEqual(backend.getSnapshot(), [])

    const later = stubApp(['timers'])
    const newerList = watch()
    emit('timersChanged', { timers: [], revision: 1 })
    reply(later[0], { timers: [wire({ id: 'newer' })], revision: 2 })
    await flush()
    assert.deepEqual(newerList.backend.getSnapshot().map((t) => t.id), ['newer'])

    stubApp(['timers'])
    const silent = watch()
    emit('timersChanged', { timers: [], revision: 0 })
    mock.timers.tick(5000)
    await flush()
    assert.equal(silent.errors.mock.callCount(), 0)
    assert.equal(errors.mock.callCount(), 0)
  })

  it('reports a start no snapshot confirms within 3 s, once and without retrying', async () => {
    mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'], now: 0 })
    const sent = stubApp(['timers'])
    const { backend, errors } = watch()
    const confirmed = backend.start(60, 'Rice')
    const lost = backend.start(60, 'Eggs')
    mock.timers.tick(2000)
    emit('timersChanged', { timers: [wire({ id: confirmed })], revision: 1 })
    emit('timersChanged', { timers: [], revision: 2 })
    mock.timers.tick(1000)
    assert.deepEqual(errors.mock.calls.map((c) => c.arguments[0].code), ['commandFailed'])
    mock.timers.tick(10_000)
    assert.equal(errors.mock.callCount(), 1)
    assert.deepEqual(sent.filter((m) => m.event === 'start').map((m) => m.data.id), [confirmed, lost])
  })

  it('moves the countdown only while visible and never completes a timer itself', async () => {
    mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'], now: 0 })
    const sent = stubApp(['timers'])
    const { backend, changes, done } = watch()
    reply(sent[0], { timers: [wire({ endsAt: 1000 })], revision: 1 })
    await flush()
    const ticks = changes.mock.callCount()
    mock.timers.tick(500)
    assert.equal(changes.mock.callCount(), ticks + 1)
    ;(globals.document as { visibilityState: string }).visibilityState = 'hidden'
    mock.timers.tick(500)
    assert.equal(changes.mock.callCount(), ticks + 1)
    ;(globals.document as { visibilityState: string }).visibilityState = 'visible'
    mock.timers.tick(5000)
    assert.equal(backend.getSnapshot()[0].done, false)
    assert.equal(done.mock.callCount(), 0)

    emit('timersChanged', { timers: [wire({ endsAt: 1000, done: true })], revision: 2 })
    assert.equal(backend.getSnapshot()[0].done, true)
    assert.equal(done.mock.callCount(), 0)
  })
})

describe('parseTimerSnapshot', () => {
  it('accepts only a revision and a timers array of well-formed timers with distinct ids', () => {
    assert.deepEqual(parseTimerSnapshot({ timers: [], revision: 0 }), { timers: [], revision: 0 })
    const bad = [null, {}, { timers: [] }, { timers: [], revision: '1' }, { timers: {}, revision: 1 }, { timers: [null] }, [wire({ pausedLeft: -1 })], [wire({ endsAt: Number.NaN })], [wire({ done: 'no' })], [wire(), wire()]]
    for (const data of bad) {
      assert.equal(parseTimerSnapshot(Array.isArray(data) ? { timers: data, revision: 1 } : data), null)
    }
  })
})
