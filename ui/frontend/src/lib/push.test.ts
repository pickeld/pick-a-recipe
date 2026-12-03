import assert from 'node:assert/strict'
import { afterEach, describe, it } from 'node:test'

import { ApiError } from './api.ts'
import { enablePush, syncPushLanguage } from './push.ts'

const globals = globalThis as Record<string, unknown>
const saved = ['navigator', 'window', 'Notification', 'fetch'].map(
  (name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)] as const,
)

function set(name: string, value: unknown) {
  Object.defineProperty(globalThis, name, { value, configurable: true, writable: true })
}

/** A browser whose subscribe() succeeds, and a server that answers `reply`. */
function stubBrowser(reply: { status: number; body: unknown }, unsubscribe: () => Promise<boolean>) {
  const calls = { unsubscribed: 0, posted: [] as string[], bodies: [] as unknown[], existing: false }
  const subscription = {
    endpoint: 'https://fcm.googleapis.com/fcm/send/new',
    toJSON: () => ({ endpoint: 'https://fcm.googleapis.com/fcm/send/new', keys: { p256dh: 'p', auth: 'a' } }),
    unsubscribe: () => {
      calls.unsubscribed += 1
      return unsubscribe()
    },
  }
  const pushManager = { getSubscription: async () => (calls.existing ? subscription : null), subscribe: async () => subscription }
  set('Notification', { requestPermission: async () => 'granted' })
  set('window', { location: { href: '/' } })
  set('navigator', { serviceWorker: { getRegistration: async () => ({ pushManager }) } })
  set('fetch', async (path: string, init?: { body?: string }) => {
    calls.posted.push(path)
    if (init?.body) calls.bodies.push(JSON.parse(init.body))
    if (path === '/api/push/vapid-key') {
      return new Response(JSON.stringify({ key: 'BAAA' }), { status: 200 })
    }
    return new Response(JSON.stringify(reply.body), { status: reply.status })
  })
  return calls
}

afterEach(() => {
  for (const [name, descriptor] of saved) {
    if (descriptor) Object.defineProperty(globalThis, name, descriptor)
    else delete globals[name]
  }
})

describe('syncPushLanguage', () => {
  it('updates the language of the existing subscription only', async () => {
    const calls = stubBrowser({ status: 200, body: { status: 'updated' } }, async () => true)
    set('window', { location: { href: '/' }, PushManager: {}, Notification: {} })
    calls.existing = true

    await syncPushLanguage('he')

    assert.deepEqual(calls.posted, ['/api/push/language'])
    assert.deepEqual(calls.bodies[0], { endpoint: 'https://fcm.googleapis.com/fcm/send/new', lang: 'he' })
  })

  it('sends one request at a time and ends on the latest choice', async () => {
    const calls = stubBrowser({ status: 200, body: { status: 'updated' } }, async () => true)
    set('window', { location: { href: '/' }, PushManager: {}, Notification: {} })
    calls.existing = true

    const first = syncPushLanguage('he')
    void syncPushLanguage('en')
    void syncPushLanguage('he')
    const last = syncPushLanguage('en')
    await Promise.all([first, last])

    assert.deepEqual(calls.bodies.map((b) => (b as { lang: string }).lang), ['he', 'en'])
  })

  it('never redirects to sign-in or throws', async () => {
    const calls = stubBrowser({ status: 401, body: {} }, async () => true)
    const location = { href: '/' }
    set('window', { location, PushManager: {}, Notification: {} })
    calls.existing = true

    await syncPushLanguage('he')

    assert.equal(location.href, '/')
  })

  it('does nothing without a subscription', async () => {
    const calls = stubBrowser({ status: 500, body: {} }, async () => true)
    set('window', { location: { href: '/' }, PushManager: {}, Notification: {} })

    await syncPushLanguage('he')

    assert.deepEqual(calls.posted, [])
  })
})

describe('enablePush', () => {
  it('keeps the subscription the server stored', async () => {
    const calls = stubBrowser({ status: 200, body: { status: 'subscribed' } }, async () => true)

    await enablePush('he')

    assert.deepEqual(calls.posted, ['/api/push/vapid-key', '/api/push/subscribe'])
    assert.equal((calls.bodies.at(-1) as { lang: string }).lang, 'he')
    assert.equal(calls.unsubscribed, 0)
  })

  it('drops the new browser subscription when the server refuses it', async () => {
    const calls = stubBrowser({ status: 400, body: { error: 'push_endpoint_not_allowed' } }, async () => true)

    await assert.rejects(enablePush(), (err: unknown) => {
      assert.ok(err instanceof ApiError)
      assert.equal(err.status, 400)
      assert.equal(err.message, 'push_endpoint_not_allowed')
      return true
    })
    assert.equal(calls.unsubscribed, 1)
  })

  it('reports the server error even when unsubscribing fails too', async () => {
    const calls = stubBrowser({ status: 500, body: { error: 'push_store_failed' } }, async () => {
      throw new Error('unsubscribe broke')
    })

    await assert.rejects(enablePush(), { message: 'push_store_failed' })
    assert.equal(calls.unsubscribed, 1)
  })
})
