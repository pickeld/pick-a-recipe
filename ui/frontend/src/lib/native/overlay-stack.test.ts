import assert from 'node:assert/strict'
import { afterEach, beforeEach, describe, it, mock } from 'node:test'

import { setAdapter, type BridgeEnvelope } from './bridge.ts'
import { closeTopOverlay, closeTransientOverlays, overlayDepth, pushOverlay } from './overlay-stack.ts'

const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
const globals = globalThis as Record<string, unknown>

let sent: BridgeEnvelope[]
let releases: Array<() => void>

const stubUserAgent = (userAgent: string) =>
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent }, configurable: true, writable: true })
const states = () => sent.filter((m) => m.event === 'overlayState').map((m) => m.data.open)
const push = (close: () => void = () => {}, transient = false) => {
  const release = pushOverlay(close, { transient })
  releases.push(release)
  return release
}

beforeEach(() => {
  sent = []
  releases = []
  const win: Record<string, unknown> = { location: { href: 'https://recipes.example/library' } }
  win.top = win
  globals.window = win
  stubUserAgent('Mozilla/5.0 PickARecipeApp/100 (ios; bridge 1)')
  setAdapter({ isAvailable: () => true, send: (message) => void sent.push(message) })
})

afterEach(() => {
  releases.forEach((release) => release())
  setAdapter(null)
  delete globals.window
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
})

describe('overlay stack', () => {
  it('posts overlayState synchronously on 0↔1 transitions only, with idempotent releases', () => {
    const first = push()
    assert.deepEqual(states(), [true])
    const second = push()
    first()
    first()
    assert.deepEqual([states(), overlayDepth()], [[true], 1])
    second()
    second()
    assert.deepEqual([states(), overlayDepth()], [[true, false], 0])
  })

  it('back asks the newest overlay to close and keeps it until the UI releases it', () => {
    assert.equal(closeTopOverlay(), false)
    const lower = mock.fn()
    const upper = mock.fn()
    push(lower)
    const releaseUpper = push(upper)
    assert.equal(closeTopOverlay(), true)
    closeTopOverlay()
    assert.deepEqual([upper.mock.callCount(), lower.mock.callCount(), overlayDepth()], [2, 0, 2])
    releaseUpper()
    closeTopOverlay()
    assert.equal(lower.mock.callCount(), 1)
  })

  it('closes only transient entries, newest first', () => {
    const order: string[] = []
    push(() => order.push('dialog'))
    push(() => order.push('menu'), true)
    push(() => order.push('select'), true)
    closeTransientOverlays()
    assert.deepEqual(order, ['select', 'menu'])
  })

  it('posts nothing in the browser', () => {
    stubUserAgent('Mozilla/5.0')
    push()()
    assert.deepEqual(sent, [])
  })
})
