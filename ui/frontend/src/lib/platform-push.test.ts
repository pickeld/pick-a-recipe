import assert from 'node:assert/strict'
import { afterEach, describe, it, mock } from 'node:test'

import { receive, setAdapter, type BridgeEnvelope } from './native/bridge.ts'
import { AppPushError, PUSH_CHANGE_TIMEOUT_MS, platform, pushLanguage } from './platform.ts'

const globals = globalThis as Record<string, unknown>
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')

function stubUa(ua: string) {
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent: ua }, configurable: true, writable: true })
  const win: Record<string, unknown> = { location: { href: 'https://recipes.example/settings' } }
  win.top = win
  globals.window = win
}

/** An app at `bridge`; `respond` returns the reply data, or undefined to stay silent. */
function stubApp(bridge: number, respond: (message: BridgeEnvelope) => Record<string, unknown> | undefined = () => ({ ok: true })) {
  stubUa(`X PickARecipeApp/9 (android; bridge ${bridge})`)
  const sent: BridgeEnvelope[] = []
  setAdapter({
    isAvailable: () => true,
    send(message) {
      sent.push(message)
      const data = respond(message)
      if (data) queueMicrotask(() => receive({ id: message.id, component: message.component, event: message.event, data }))
    },
  })
  return sent
}

const code = (expected: string) => (error: unknown) => error instanceof AppPushError && error.code === expected

afterEach(() => {
  setAdapter(null)
  mock.timers.reset()
  delete globals.window
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
})

describe('platform.push', () => {
  it('is available only from bridge level 3, and only in the app', () => {
    stubApp(2)
    assert.equal(platform.push.isAvailable(), false)
    stubApp(3)
    assert.equal(platform.push.isAvailable(), true)
    stubUa('Mozilla/5.0')
    assert.equal(platform.push.isAvailable(), false)
  })

  it('reads the status the app reports', async () => {
    const sent = stubApp(3, () => ({ ok: true, supported: true, enabled: true, permission: 'granted' }))
    assert.deepEqual(await platform.push.status(), { supported: true, enabled: true, permission: 'granted' })
    assert.equal(sent[0].component, 'push')
    assert.equal(sent[0].event, 'status')
  })

  it('reads anything unexpected as unsupported or off', async () => {
    stubApp(3, () => ({ ok: true, supported: 'yes', enabled: 1, permission: 'maybe' }))
    assert.deepEqual(await platform.push.status(), { supported: false, enabled: false, permission: 'default' })
    stubApp(3, () => ({ ok: false, error: 'failed' }))
    assert.deepEqual(await platform.push.status(), { supported: false, enabled: false, permission: 'default' })
    stubApp(2)
    assert.deepEqual(await platform.push.status(), { supported: false, enabled: false, permission: 'default' })
  })

  it('enables in the page language, waiting as long as a permission prompt may take', async () => {
    const sent = stubApp(3)
    await platform.push.enable('he-IL')
    assert.equal(sent[0].event, 'enable')
    assert.equal(sent[0].data.lang, 'he')
    await platform.push.disable()
    assert.equal(sent[1].event, 'disable')
  })

  it('passes the app error code on, and turns anything malformed into failed', async () => {
    stubApp(3, () => ({ ok: false, error: 'permission_denied' }))
    await assert.rejects(platform.push.enable('en'), code('permission_denied'))
    stubApp(3, () => ({ ok: false, error: 'Bad <code>' }))
    await assert.rejects(platform.push.disable(), code('failed'))
    stubApp(3, () => ({ ok: 'true' }))
    await assert.rejects(platform.push.enable('en'), code('failed'))
  })

  it('treats no reply within the change timeout as failed', async () => {
    mock.timers.enable({ apis: ['setTimeout'] })
    stubApp(3, () => undefined)
    const pending = platform.push.enable('en')
    mock.timers.tick(PUSH_CHANGE_TIMEOUT_MS - 1)
    let settled = false
    void pending.catch(() => (settled = true))
    await Promise.resolve()
    assert.equal(settled, false)
    mock.timers.tick(1)
    await assert.rejects(pending, code('failed'))
  })

  it('refuses without the push component', async () => {
    stubApp(2)
    await assert.rejects(platform.push.enable('en'), code('unsupported'))
  })

  it('posts the language without waiting, only in an app that has push', () => {
    const sent = stubApp(3, () => undefined)
    assert.equal(platform.push.syncLanguage('en-US'), true)
    assert.equal(sent[0].event, 'language')
    assert.equal(sent[0].data.lang, 'en')
    stubApp(2)
    assert.equal(platform.push.syncLanguage('he'), false)
  })

  it('maps a language tag to a push language', () => {
    assert.equal(pushLanguage('he'), 'he')
    assert.equal(pushLanguage('HE-il'), 'he')
    assert.equal(pushLanguage('en-GB'), 'en')
    assert.equal(pushLanguage('fr'), 'en')
  })
})
