import assert from 'node:assert/strict'
import { beforeEach, describe, it } from 'node:test'

import { idbGet, idbSet } from './idb.ts'

/** A stand-in for IndexedDB: one in-memory store per opened connection's database, connections that can be closed. */
type FakeDb = { closed: boolean; onclose: (() => void) | null; onversionchange: (() => void) | null; close: () => void; transaction: () => unknown }

const data = new Map<string, unknown>()
let connections: FakeDb[] = []

function fakeDb(): FakeDb {
  const db: FakeDb = {
    closed: false,
    onclose: null,
    onversionchange: null,
    close: () => {
      db.closed = true
    },
    transaction: () => {
      if (db.closed) throw new DOMException('The database connection is closing.', 'InvalidStateError')
      const tx = {
        oncomplete: null as (() => void) | null,
        onabort: null as (() => void) | null,
        error: null,
        objectStore: () => ({
          put: (value: unknown, key: string) => data.set(key, value),
          delete: (key: string) => data.delete(key),
          get: (key: string) => {
            const req = { result: undefined as unknown, onsuccess: null as (() => void) | null }
            setTimeout(() => {
              req.result = data.get(key)
              req.onsuccess?.()
            })
            return req
          },
        }),
      }
      setTimeout(() => setTimeout(() => tx.oncomplete?.()))
      return tx
    },
  }
  return db
}

Object.defineProperty(globalThis, 'indexedDB', {
  configurable: true,
  value: {
    open: () => {
      const db = fakeDb()
      connections.push(db)
      const req = { result: db, onsuccess: null as (() => void) | null, onerror: null, onupgradeneeded: null }
      setTimeout(() => req.onsuccess?.())
      return req
    },
  },
})

describe('idb', () => {
  beforeEach(async () => {
    // Leaves the module with no cached connection: close whatever it holds.
    for (const db of connections) {
      db.closed = true
      db.onclose?.()
    }
    connections = []
    data.clear()
  })

  it('reuses one connection', async () => {
    await idbSet('a', 1)
    await idbSet('b', 2)
    assert.equal(await idbGet('a'), 1)
    assert.equal(connections.length, 1)
  })

  it('writes on a fresh connection when the cached one was closed without telling', async () => {
    await idbSet('a', 1)
    connections[0].closed = true
    await idbSet('a', 2)
    assert.equal(connections.length, 2)
    assert.equal(await idbGet('a'), 2)
  })

  it('reopens after the browser closes the connection or another version needs it', async () => {
    await idbSet('a', 1)
    connections[0].closed = true
    connections[0].onclose?.()
    await idbSet('a', 2)
    assert.equal(connections.length, 2)
    connections[1].onversionchange?.()
    assert.equal(connections[1].closed, true)
    assert.equal(await idbGet('a'), 2)
    assert.equal(connections.length, 3)
  })
})
