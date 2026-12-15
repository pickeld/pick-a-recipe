import { ApiError, request } from '@/lib/api'
import { idbAdopt, idbDel, idbGet, idbPurge, idbSetIf } from '@/lib/idb'
import {
  adoptLegacyShopping, cacheBuster, imageScopeKey, keepOthersQueues, purgeOffline, readLastUser, rememberUser, writeScoped, type ActiveScope,
  type KeyValueStore,
} from '@/lib/offline-cache'
import type { SessionUser } from '@/types'

export const ORIGIN = new URL(document.baseURI).origin
// This module sits in the entry chunk, whose hashed name changes with every build.
export const BUSTER = cacheBuster(import.meta.url)

export const idbStore: KeyValueStore = { get: (key) => idbGet(key), del: idbDel, setIf: idbSetIf, purge: idbPurge, adopt: idbAdopt }

function localStore(): Storage | undefined {
  try {
    return window.localStorage
  } catch {
    return undefined
  }
}

export const lastUser = () => readLastUser(localStore(), ORIGIN)
export const rememberLastUser = (user: string) => rememberUser(localStore(), ORIGIN, user)
export const adoptLegacy = (active: ActiveScope) => adoptLegacyShopping(idbStore, localStore(), active)

/** Records the confirmed user's scope, once the server has confirmed them (the retired service worker read it). */
export const announceScope = (active: ActiveScope) =>
  writeScoped(idbStore, active, imageScopeKey(active.origin), active.scope).catch(() => false)

export type Identity = { user: string } | 'signed-out' | 'unreachable'

/** Who the server says is signed in. Never redirects: a 401 is an answer here, not an error. */
export async function whoIsSignedIn(): Promise<Identity> {
  try {
    return { user: (await request<SessionUser>('/api/me', { handle401: true })).user }
  } catch (error) {
    return error instanceof ApiError && error.status === 401 ? 'signed-out' : 'unreachable'
  }
}

// Every tab and WebView of this origin hears about a purge, so none keeps showing or saving purged data.
const channel = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel('par-offline')

export function onPurgedElsewhere(listener: () => void): () => void {
  const handle = (event: MessageEvent<{ purged?: string }>) => {
    if (event.data?.purged === ORIGIN) listener()
  }
  channel?.addEventListener('message', handle)
  return () => channel?.removeEventListener('message', handle)
}

export async function purgeOfflineData(options: { user?: string; keep?: (key: string) => boolean } = {}): Promise<void> {
  try {
    await purgeOffline({
      kv: idbStore,
      storage: localStore(),
      caches: typeof caches === 'undefined' ? undefined : caches,
      origin: ORIGIN,
      token: `${Date.now()}-${Math.random()}`,
      ...options,
    })
  } finally {
    channel?.postMessage({ purged: ORIGIN })
  }
}

/**
 * Purges everything but other users' shopping queues: `user`'s own queue goes, since sign-out counted it
 * and asked first. Waits at most `timeoutMs`, so a stuck IndexedDB cannot keep the user signed in.
 */
export function purgeBeforeSignOut(user: string | undefined, timeoutMs = 500): Promise<void> {
  return Promise.race([
    purgeOfflineData({ keep: keepOthersQueues(ORIGIN, user) }).catch(() => undefined),
    new Promise<void>((resolve) => setTimeout(resolve, timeoutMs)),
  ])
}
