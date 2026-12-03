import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import type { PersistedClient } from '@tanstack/react-query-persist-client'

import {
  activateScope,
  adoptLegacyShopping,
  cacheBuster,
  imageScopeKey,
  keepOthersQueues,
  lastGoodData,
  lastUserKey,
  persistKey,
  purgeMarkerKey,
  purgeOffline,
  readLastUser,
  rememberUser,
  scopedKey,
  scopedStorage,
  shouldPersistKey,
  userScope,
  writeScoped,
  type KeyValueStore,
} from './offline-cache.ts'

const ORIGIN = 'https://recipes.example'

class MemoryKv implements KeyValueStore {
  data = new Map<string, unknown>()
  async get(key: string) { return this.data.get(key) }
  async del(key: string) { this.data.delete(key) }
  async setIf(key: string, value: unknown, guard: string, expected: unknown) {
    if (this.data.get(guard) !== expected) return false
    this.data.set(key, value)
    return true
  }
  async purge(what: { keys: string[]; prefixes: string[]; keep?: (key: string) => boolean }, marker?: string, token?: string) {
    what.keys.filter((key) => !what.keep?.(key)).forEach((key) => this.data.delete(key))
    for (const key of [...this.data.keys()]) {
      if (what.prefixes.some((prefix) => key.startsWith(prefix)) && !what.keep?.(key)) this.data.delete(key)
    }
    if (marker !== undefined) this.data.set(marker, token)
  }
  async adopt(from: string, to: string, guard: string, expected: unknown) {
    const source = this.data.get(from)
    if (this.data.get(guard) !== expected || !Array.isArray(source)) return false
    const target = this.data.get(to)
    this.data.set(to, [...(Array.isArray(target) ? target : []), ...source])
    this.data.delete(from)
    return true
  }
}

class MemoryStorage {
  data = new Map<string, string>()
  get length() { return this.data.size }
  key(i: number) { return [...this.data.keys()][i] ?? null }
  getItem(key: string) { return this.data.get(key) ?? null }
  setItem(key: string, value: string) { this.data.set(key, value) }
  removeItem(key: string) { this.data.delete(key) }
}

describe('shouldPersistKey', () => {
  it('keeps the kitchen reads a shopper needs offline', () => {
    for (const key of [
      ['kitchen', 'shopping', 'lists'],
      ['kitchen', 'shopping', 'items', 3],
      ['kitchen', 'shopping', 'items', 'default'],
      ['kitchen', 'recipes', { q: 'soup' }],
      ['kitchen', 'recipes', 'count'],
      ['kitchen', 'recipe', 'abc', null, 'original'],
      ['kitchen', 'tags'],
      ['kitchen', 'collections'],
      ['kitchen', 'plan', '2026-12-01', '2026-12-07'],
    ]) assert.equal(shouldPersistKey(key), true, JSON.stringify(key))
  })

  it('leaves out sessions, admin data, AI answers, live jobs and the calendar feed secret', () => {
    for (const key of [
      ['session'], ['authStatus'], ['setupInfo'], ['config'], ['aiProviders'], ['modelCatalog', 'x', 'y'], ['users'],
      ['jobs'], ['pending-uploads'], ['pending-upload', 'u1'], ['tasks', 'mine'], ['recipes'], ['history-item', 1],
      ['history-recent'], ['history-recent-failed'],
      ['kitchen', 'recipes', 'picker', 'soup'], ['kitchen', 'ics'], ['kitchen', 'import', 'sources'],
      ['kitchen', 'review', 'a'], ['kitchen', 'substitute', 'a', 'egg'], ['kitchen', 'shared', 't', null],
      ['kitchen', 'souschef', 'diets'], ['kitchen', 'shopping'], ['kitchen', 'stats', 2026], ['kitchen', 'cook-log'],
      ['kitchen'], [],
    ]) assert.equal(shouldPersistKey(key), false, JSON.stringify(key))
  })

  it('matches whole key elements, not string prefixes', () => {
    assert.equal(shouldPersistKey(['kitchen', 'planner']), false)
    assert.equal(shouldPersistKey(['kitchen', 'recipes-old']), false)
  })
})

describe('lastGoodData', () => {
  const query = (status: 'success' | 'error' | 'pending', data: unknown) => ({
    queryKey: ['kitchen', 'tags'], queryHash: status, dehydratedAt: 1,
    state: {
      status, data, error: status === 'error' ? new Error('Failed to fetch') : null, fetchFailureCount: status === 'error' ? 2 : 0,
      fetchFailureReason: null, dataUpdatedAt: 1, dataUpdateCount: 1, errorUpdatedAt: 0, errorUpdateCount: 0,
      isInvalidated: false, fetchStatus: 'idle' as const, fetchMeta: null,
    },
  })

  it('saves data whose refetch failed as a success, and leaves the rest alone', () => {
    const saved: PersistedClient = {
      timestamp: 1, buster: 'b',
      clientState: { mutations: [], queries: [query('error', { tags: [] }), query('success', { tags: ['a'] }), query('error', undefined)] },
    }
    const [failed, good, empty] = lastGoodData(saved).clientState.queries
    assert.equal(failed.state.status, 'success')
    assert.equal(failed.state.error, null)
    assert.equal(failed.state.fetchFailureCount, 0)
    assert.deepEqual(failed.state.data, { tags: [] })
    assert.equal(good, saved.clientState.queries[1])
    assert.equal(empty.state.status, 'error')
  })
})

describe('keys', () => {
  it('scopes by origin and user, and a user name cannot reach into another scope', () => {
    assert.equal(persistKey(userScope(ORIGIN, 'cook')), 'rq:v1:https://recipes.example|cook')
    assert.equal(scopedKey(userScope(ORIGIN, 'a|b'), 'shopping:queue'), 'https://recipes.example|a%7Cb|shopping:queue')
    assert.equal(userScope(ORIGIN, 'a|b').startsWith(`${userScope(ORIGIN, 'a')}|`), false)
  })

  it('busts the cache with every build', () => {
    assert.equal(cacheBuster('https://recipes.example/assets/index-1a2b3c4d.js'), '1:/assets/index-1a2b3c4d.js')
    assert.notEqual(cacheBuster('https://x/assets/index-1a2b3c4d.js'), cacheBuster('https://x/assets/index-5e6f7a8b.js'))
  })

  it('remembers the last user per origin', () => {
    const storage = new MemoryStorage()
    assert.equal(readLastUser(storage, ORIGIN), null)
    rememberUser(storage, ORIGIN, 'cook')
    assert.equal(readLastUser(storage, ORIGIN), 'cook')
    assert.equal(readLastUser(storage, 'http://other.example'), null)
    assert.equal(readLastUser(undefined, ORIGIN), null)
  })
})

describe('scoped writes', () => {
  const purge = (kv: KeyValueStore, token: string) =>
    purgeOffline({ kv, storage: undefined, caches: undefined, origin: ORIGIN, token })

  it('read and write only their own scope', async () => {
    const kv = new MemoryKv()
    const storage = scopedStorage(kv, await activateScope(kv, ORIGIN, 'cook'), () => assert.fail('not purged'))
    await storage.setItem('ignored', '{"a":1}')
    assert.deepEqual([...kv.data.keys()], ['rq:v1:https://recipes.example|cook'])
    assert.equal(await storage.getItem(), '{"a":1}')
    await storage.removeItem()
    assert.equal(kv.data.size, 0)
  })

  it('cannot write back after a purge from any tab, and say so', async () => {
    const kv = new MemoryKv()
    const thisTab = await activateScope(kv, ORIGIN, 'cook')
    const otherTab = await activateScope(kv, ORIGIN, 'cook')
    let purged = 0
    const storage = scopedStorage(kv, thisTab, () => purged++)
    await purge(kv, 't1')
    await storage.setItem('ignored', '{"late":true}')
    assert.equal(await writeScoped(kv, otherTab, scopedKey(otherTab.scope, 'shopping:queue'), []), false)
    assert.deepEqual([...kv.data.keys()], [purgeMarkerKey(ORIGIN)])
    assert.equal(purged, 1)

    const fresh = await activateScope(kv, ORIGIN, 'cook')
    assert.equal(await writeScoped(kv, fresh, persistKey(fresh.scope), '{}'), true)
  })
})

describe('adoptLegacyShopping', () => {
  it('moves the unscoped queue behind the user’s own, and drops the unscoped list copies', async () => {
    const kv = new MemoryKv()
    const storage = new MemoryStorage()
    const active = await activateScope(kv, ORIGIN, 'cook')
    kv.data.set('shopping:queue', [{ op: 'delete', id: 2 }])
    kv.data.set('shopping:payload:1', {})
    kv.data.set(scopedKey(active.scope, 'shopping:queue'), [{ op: 'delete', id: 1 }])
    storage.setItem('shopping:list', '1')
    await adoptLegacyShopping(kv, storage, active)
    assert.deepEqual([...kv.data.entries()], [[scopedKey(active.scope, 'shopping:queue'), [{ op: 'delete', id: 1 }, { op: 'delete', id: 2 }]]])
    assert.equal(storage.length, 0)
  })

  it('leaves the queue alone once another tab has purged', async () => {
    const kv = new MemoryKv()
    const active = await activateScope(kv, ORIGIN, 'cook')
    await purgeOffline({ kv, storage: undefined, caches: undefined, origin: ORIGIN, token: 't', user: 'cook' })
    kv.data.set('shopping:queue', [{ op: 'delete', id: 2 }])
    await adoptLegacyShopping(kv, undefined, active)
    assert.deepEqual(kv.data.get('shopping:queue'), [{ op: 'delete', id: 2 }])
  })
})

describe('purgeOffline', () => {
  function seed() {
    const kv = new MemoryKv()
    const storage = new MemoryStorage()
    const names = ['par-img-v1', 'par-api-v1', 'workbox-precache-v2', 'unrelated']
    const caches = {
      keys: async () => [...names],
      delete: async (name: string) => { names.splice(names.indexOf(name), 1); return true },
    }
    for (const user of ['ann', 'anna', 'bob']) {
      const scope = userScope(ORIGIN, user)
      kv.data.set(persistKey(scope), '{}')
      kv.data.set(scopedKey(scope, 'shopping:queue'), [])
      kv.data.set(scopedKey(scope, 'shopping:payload:1'), {})
      storage.setItem(scopedKey(scope, 'shopping:list'), '1')
    }
    kv.data.set(persistKey(userScope('http://other.example', 'ann')), '{}')
    kv.data.set('shopping:queue', [])
    kv.data.set('shopping:payload:default', {})
    storage.setItem('shopping:list', '2')
    storage.setItem('pick-a-recipe-theme', 'light')
    kv.data.set(imageScopeKey(ORIGIN), userScope(ORIGIN, 'ann'))
    rememberUser(storage, ORIGIN, 'ann')
    return { kv, storage, caches, names }
  }
  const scopeKeys = (kv: MemoryKv) => [...kv.data.keys()].filter((key) => key !== purgeMarkerKey(ORIGIN)).sort()

  it('drops one user, and only that user, on a change of user', async () => {
    const { kv, storage, caches, names } = seed()
    await purgeOffline({ kv, storage, caches, origin: ORIGIN, token: 't', user: 'ann' })
    assert.deepEqual(scopeKeys(kv), [
      'https://recipes.example|anna|shopping:payload:1',
      'https://recipes.example|anna|shopping:queue',
      'https://recipes.example|bob|shopping:payload:1',
      'https://recipes.example|bob|shopping:queue',
      'rq:v1:http://other.example|ann',
      'rq:v1:https://recipes.example|anna',
      'rq:v1:https://recipes.example|bob',
      'shopping:payload:default',
      'shopping:queue',
    ])
    assert.equal(storage.getItem(lastUserKey(ORIGIN)), null)
    assert.equal(storage.getItem(scopedKey(userScope(ORIGIN, 'anna'), 'shopping:list')), '1')
    assert.deepEqual(names, ['workbox-precache-v2', 'unrelated'])
    assert.equal(kv.data.get(purgeMarkerKey(ORIGIN)), 't')
  })

  it('keeps the last user mark when it names someone else', async () => {
    const { kv, storage, caches } = seed()
    await purgeOffline({ kv, storage, caches, origin: ORIGIN, token: 't', user: 'bob' })
    assert.equal(storage.getItem(lastUserKey(ORIGIN)), 'ann')
  })

  it('drops every user at this origin on sign-out, except what it is told to keep', async () => {
    const { kv, storage, caches } = seed()
    await purgeOffline({ kv, storage, caches, origin: ORIGIN, token: 't', keep: (key) => key.endsWith('|shopping:queue') })
    assert.deepEqual(scopeKeys(kv), [
      'https://recipes.example|anna|shopping:queue',
      'https://recipes.example|ann|shopping:queue',
      'https://recipes.example|bob|shopping:queue',
      'rq:v1:http://other.example|ann',
    ])
    assert.deepEqual([...storage.data.keys()], ['pick-a-recipe-theme'])
  })

  it('keeps other users’ queues on sign-out, and drops the signing-out user’s own', async () => {
    const { kv, storage, caches } = seed()
    await purgeOffline({ kv, storage, caches, origin: ORIGIN, token: 't', keep: keepOthersQueues(ORIGIN, 'ann') })
    assert.deepEqual(scopeKeys(kv), [
      'https://recipes.example|anna|shopping:queue',
      'https://recipes.example|bob|shopping:queue',
      'rq:v1:http://other.example|ann',
    ])
  })

  it('keeps every queue on sign-out when no user was confirmed', async () => {
    const { kv, storage, caches } = seed()
    await purgeOffline({ kv, storage, caches, origin: ORIGIN, token: 't', keep: keepOthersQueues(ORIGIN, undefined) })
    assert.equal(scopeKeys(kv).filter((key) => key.endsWith('|shopping:queue')).length, 3)
    assert.ok(kv.data.has('shopping:queue'), 'the unscoped queue from an older version has no known owner')
  })

  it('drops the unscoped queue on sign-out of a confirmed user', async () => {
    const { kv, storage, caches } = seed()
    await purgeOffline({ kv, storage, caches, origin: ORIGIN, token: 't', keep: keepOthersQueues(ORIGIN, 'ann') })
    assert.ok(!kv.data.has('shopping:queue'))
  })

  it('still clears storage when the caches refuse', async () => {
    const { kv, storage } = seed()
    const caches = { keys: () => Promise.reject(new Error('blocked')), delete: () => Promise.reject(new Error('blocked')) }
    await purgeOffline({ kv, storage, caches, origin: ORIGIN, token: 't' })
    assert.deepEqual(scopeKeys(kv), ['rq:v1:http://other.example|ann'])
  })
})
