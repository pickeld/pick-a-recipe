import assert from 'node:assert/strict'
import { afterEach, describe, it } from 'node:test'

import { ApiError } from './api.ts'
import { enablePush } from './push.ts'

const globals = globalThis as Record<string, unknown>
const saved = ['navigator', 'window', 'Notification', 'fetch'].map(
  (name) => [name, Object.getOwnPropertyDescriptor(globalThis, name)] as const,
)

function set(name: string, value: unknown) {
  Object.defineProperty(globalThis, name, { value, configurable: true, writable: true })
}

/** A browser whose subscribe() succeeds, and a server that answers `reply`. */
function stubBrowser(reply: { status: number; body: unknown }, unsubscribe: () => Promise<boolean>) {
  const calls = { unsubscribed: 0, posted: [] as string[] }
  const subscription = {
    endpoint: 'https://fcm.googleapis.com/fcm/send/new',
    toJSON: () => ({ endpoint: 'https://fcm.googleapis.com/fcm/send/new', keys: { p256dh: 'p', auth: 'a' } }),
    unsubscribe: () => {
      calls.unsubscribed += 1
      return unsubscribe()
    },
  }
  const pushManager = { getSubscription: async () => null, subscribe: async () => subscription }
  set('Notification', { requestPermission: async () => 'granted' })
  set('window', { location: { href: '/' } })
  set('navigator', { serviceWorker: { getRegistration: async () => ({ pushManager }) } })
  set('fetch', async (path: string) => {
    calls.posted.push(path)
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

describe('enablePush', () => {
  it('keeps the subscription the server stored', async () => {
    const calls = stubBrowser({ status: 200, body: { status: 'subscribed' } }, async () => true)

    await enablePush()

    assert.deepEqual(calls.posted, ['/api/push/vapid-key', '/api/push/subscribe'])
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
