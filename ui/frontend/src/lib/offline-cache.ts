/**
 * What the app keeps for offline use, and under which keys.
 *
 * Everything is scoped to the server origin and the signed-in user, so one
 * device can be shared without one account's data showing up for another.
 * The query cache persists only an allow-list of kitchen reads. A purge
 * (sign-out, a 401, another user) bumps a marker in the same transaction as
 * its deletes, and every write checks that marker, so no tab can write a
 * purged user's data back.
 */
import type { PersistedClient } from '@tanstack/react-query-persist-client'

export const PERSIST_SCHEMA = 1
export const PERSIST_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000

type Key = readonly unknown[]

// Matched on whole key elements, so ['kitchen', 'recipe'] does not cover ['kitchen', 'recipes'].
const PERSISTED: Key[] = [
  ['kitchen', 'shopping', 'lists'],
  ['kitchen', 'shopping', 'items'],
  ['kitchen', 'recipes'],
  ['kitchen', 'recipe'],
  ['kitchen', 'tags'],
  ['kitchen', 'collections'],
  ['kitchen', 'plan'],
]
const NEVER: Key[] = [['kitchen', 'recipes', 'picker']]

const startsWith = (key: Key, prefix: Key) => prefix.every((part, i) => key[i] === part)

/** Query key prefixes that get the persisted cache's gcTime. */
export const PERSISTED_PREFIXES: readonly Key[] = PERSISTED

export function shouldPersistKey(key: Key): boolean {
  return PERSISTED.some((prefix) => startsWith(key, prefix)) && !NEVER.some((prefix) => startsWith(key, prefix))
}

/** A refetch that failed (no network, say) leaves the last good data on screen: save it as the success it was. */
export function lastGoodData(client: PersistedClient): PersistedClient {
  const queries = client.clientState.queries.map((query) =>
    query.state.status === 'error' && query.state.data !== undefined
      ? { ...query, state: { ...query.state, status: 'success' as const, error: null, fetchFailureCount: 0, fetchFailureReason: null } }
      : query)
  return { ...client, clientState: { ...client.clientState, queries } }
}

/** Changes with every build, so a cache dehydrated by older code is dropped instead of restored. */
export function cacheBuster(entryUrl: string): string {
  return `${PERSIST_SCHEMA}:${new URL(entryUrl).pathname}`
}

export const userScope = (origin: string, user: string) => `${origin}|${encodeURIComponent(user)}`
export const persistKey = (scope: string) => `rq:v1:${scope}`
export const scopedKey = (scope: string, name: string) => `${scope}|${name}`
export const lastUserKey = (origin: string) => `par:lastUser:${origin}`
export const purgeMarkerKey = (origin: string) => `par:purge:${origin}`
/** The confirmed user's scope. The retired service worker named its image cache after it; nothing reads it now. */
export const imageScopeKey = (origin: string) => `par:scope:${origin}`

type KeyStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem' | 'key' | 'length'>

export function readLastUser(storage: KeyStorage | undefined, origin: string): string | null {
  try {
    return storage?.getItem(lastUserKey(origin)) || null
  } catch {
    return null
  }
}

export function rememberUser(storage: KeyStorage | undefined, origin: string, user: string): void {
  try {
    storage?.setItem(lastUserKey(origin), user)
  } catch {
    // Storage refused: the next offline load just has no cache to show.
  }
}

function removeKeys(storage: KeyStorage, match: (key: string) => boolean): void {
  const keys: string[] = []
  for (let i = 0; i < storage.length; i++) {
    const key = storage.key(i)
    if (key !== null && match(key)) keys.push(key)
  }
  keys.forEach((key) => storage.removeItem(key))
}

export type KeyValueStore = {
  get(key: string): Promise<unknown>
  del(key: string): Promise<void>
  /** Writes only while `guard` holds `expected`; resolves to whether it wrote. Rejects when storage fails. */
  setIf(key: string, value: unknown, guard: string, expected: unknown): Promise<boolean>
  /** Deletes the keys and prefixes `keep` does not claim, and sets `marker` to `token` if given, atomically. */
  purge(what: { keys: string[]; prefixes: string[]; keep?: (key: string) => boolean }, marker?: string, token?: string): Promise<void>
  /** Appends the array at `from` to the one at `to` and deletes `from` while `guard` holds `expected`, atomically. */
  adopt(from: string, to: string, guard: string, expected: unknown): Promise<boolean>
}

/** One user's offline data, as of the last purge this page had seen when it took the user on. */
export type ActiveScope = { origin: string; user: string; scope: string; token: unknown }

export async function activateScope(kv: KeyValueStore, origin: string, user: string): Promise<ActiveScope> {
  return { origin, user, scope: userScope(origin, user), token: await kv.get(purgeMarkerKey(origin)) }
}

/** Writes for `active` unless a purge, from any tab, came after it was taken on. */
export function writeScoped(kv: KeyValueStore, active: ActiveScope, key: string, value: unknown): Promise<boolean> {
  return kv.setIf(key, value, purgeMarkerKey(active.origin), active.token)
}

/** The persister's storage for `active`. A refused save means another tab purged it: `onPurged` runs. */
export function scopedStorage(kv: KeyValueStore, active: ActiveScope, onPurged: () => void) {
  const key = persistKey(active.scope)
  return {
    getItem: async () => {
      const value = await kv.get(key)
      return typeof value === 'string' ? value : null
    },
    setItem: async (_key: string, value: string) => {
      if (!(await writeScoped(kv, active, key, value))) onPurged()
    },
    removeItem: () => kv.del(key),
  }
}

// From before keys were scoped to a user.
const LEGACY_QUEUE = 'shopping:queue'

/** The shopping page's queue of offline edits, under each user's scope. */
export const OUTBOX = 'shopping:queue'
export const isOutboxKey = (key: string) => key.endsWith(`|${OUTBOX}`)
/**
 * What a sign-out keeps: every user's queue but the one signing out, whose edits it counted and the user
 * agreed to discard. With no confirmed user it counted nothing, so it keeps every queue, the unscoped one
 * from before keys were scoped to a user included.
 */
export const keepOthersQueues = (origin: string, user: string | undefined) => (key: string) =>
  user === undefined
    ? isOutboxKey(key) || key === LEGACY_QUEUE
    : isOutboxKey(key) && !key.startsWith(`${userScope(origin, user)}|`)
const LEGACY_PAYLOADS = 'shopping:payload:'
const LEGACY_LIST = 'shopping:list'

export const hasLegacyShopping = async (kv: KeyValueStore) => (await kv.get(LEGACY_QUEUE)) !== undefined

/** Moves the unscoped shopping queue to `active`, to be replayed once as that user, and drops the unscoped list copies. */
export async function adoptLegacyShopping(kv: KeyValueStore, storage: KeyStorage | undefined, active: ActiveScope): Promise<void> {
  await kv.adopt(LEGACY_QUEUE, scopedKey(active.scope, OUTBOX), purgeMarkerKey(active.origin), active.token)
  await kv.purge({ keys: [], prefixes: [LEGACY_PAYLOADS] })
  try {
    storage?.removeItem(LEGACY_LIST)
  } catch {
    // Storage unavailable: nothing was kept there either.
  }
}

export type PurgeTarget = {
  kv: KeyValueStore
  storage: KeyStorage | undefined
  caches: Pick<CacheStorage, 'keys' | 'delete'> | undefined
  origin: string
  /** New value for the purge marker; anything no tab holds yet. */
  token: string
  /** One user's data on a change of user; every user at `origin` when omitted. */
  user?: string
  /** IndexedDB keys to leave in place. */
  keep?: (key: string) => boolean
}

export async function purgeOffline({ kv, storage, caches, origin, token, user, keep }: PurgeTarget): Promise<void> {
  const prefix = user === undefined ? `${origin}|` : `${userScope(origin, user)}|`
  try {
    if (storage) {
      removeKeys(storage, (key) => key.startsWith(prefix) || (user === undefined && key === LEGACY_LIST))
      if (user === undefined || readLastUser(storage, origin) === user) storage.removeItem(lastUserKey(origin))
    }
  } catch {
    // Storage unavailable: nothing was kept there either.
  }
  const what = user === undefined
    ? { keys: [LEGACY_QUEUE, imageScopeKey(origin)], prefixes: [persistKey(prefix), prefix, LEGACY_PAYLOADS], keep }
    : { keys: [persistKey(userScope(origin, user)), imageScopeKey(origin)], prefixes: [prefix], keep }
  await Promise.all([kv.purge(what, purgeMarkerKey(origin), token), dropCaches(caches)])
}

// Caches left by the retired service worker cannot vary on the session cookie, so they go too.
async function dropCaches(caches: PurgeTarget['caches']): Promise<void> {
  try {
    const names = (await caches?.keys()) ?? []
    await Promise.all(names.filter((name) => name.startsWith('par-')).map((name) => caches?.delete(name)))
  } catch {
    // Cache Storage unavailable: nothing was cached there either.
  }
}
