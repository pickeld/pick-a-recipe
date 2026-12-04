import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query'
import {
  persistQueryClientRestore, persistQueryClientSave, persistQueryClientSubscribe, type PersistQueryClientOptions,
} from '@tanstack/react-query-persist-client'
import { createAsyncStoragePersister } from '@tanstack/query-async-storage-persister'

import { OfflineScopeContext } from '@/hooks/use-offline-scope'
import { idbGet } from '@/lib/idb'
import { on } from '@/lib/native/bridge'
import { isPageVisible, subscribePageVisibility } from '@/lib/platform'
import {
  PERSIST_MAX_AGE_MS, activateScope, hasLegacyShopping, isOutboxKey, lastGoodData, scopedKey, scopedStorage, shouldPersistKey,
  writeScoped, type ActiveScope,
} from '@/lib/offline-cache'
import {
  BUSTER, ORIGIN, adoptLegacy, announceScope, idbStore, lastUser, onPurgedElsewhere, purgeOfflineData, rememberLastUser, whoIsSignedIn,
  type Identity,
} from '@/lib/offline-data'

function persistOptions(client: QueryClient, active: ActiveScope, onPurged: () => void): PersistQueryClientOptions {
  return {
    queryClient: client,
    persister: createAsyncStoragePersister({
      storage: scopedStorage(idbStore, active, onPurged),
      serialize: (saved) => JSON.stringify(lastGoodData(saved)),
    }),
    maxAge: PERSIST_MAX_AGE_MS,
    buster: BUSTER,
    dehydrateOptions: { shouldDehydrateQuery: (query) => query.state.data != null && shouldPersistKey(query.queryKey) },
  }
}

/**
 * QueryClientProvider that restores a user's saved kitchen queries only once
 * the server has said who is signed in, and keeps saving them.
 *
 * A different user, or a 401, purges the saved data before anything of it is
 * shown. When the server cannot be reached at all, the last user it confirmed
 * gets their saved data: every sign-in path passes a 401 or a sign-out first,
 * and both purge it. Those two purges keep each user's queue of shopping
 * edits, which only ever goes out under its owner's session; an explicit
 * sign-out asks before discarding it.
 */
export function OfflineQueryProvider({ client, children }: { client: QueryClient; children: ReactNode }) {
  const [active, setActive] = useState<ActiveScope | null>(null)
  const [verified, setVerified] = useState(false)
  const activeRef = useRef<ActiveScope | null>(null)
  const subscription = useRef<(() => void) | undefined>(undefined)
  const queue = useRef(Promise.resolve())
  // The scope whose legacy adoption has succeeded, so later confirmations of the same user skip it.
  const settled = useRef<ActiveScope | null>(null)

  const serially = useCallback((step: () => Promise<void>) => {
    const next = queue.current.then(step)
    queue.current = next.catch(() => undefined)
    return next
  }, [])

  const drop = useCallback(() => {
    subscription.current?.()
    subscription.current = undefined
    activeRef.current = null
    setActive(null)
    setVerified(false)
    client.clear()
  }, [client])

  const apply = useCallback((identity: Identity) => serially(async () => {
    const current = activeRef.current
    const remembered = current?.user ?? lastUser()
    if (identity === 'unreachable') {
      if (current || !remembered) return
      const next = await activateScope(idbStore, ORIGIN, remembered)
      activeRef.current = next
      setActive(next)
      return
    }
    if (identity === 'signed-out') {
      if (current) drop()
      if (remembered || (await hasLegacyShopping(idbStore))) await purgeOfflineData({ keep: isOutboxKey })
      return
    }
    // Housekeeping that fails (storage full, a closed connection) must not keep the user's scope from activating.
    if (current?.user === identity.user) {
      // Every /api/me refetch lands here; once this scope's housekeeping has succeeded, skip its writes.
      if (settled.current !== current) {
        if (await adoptLegacy(current).then(() => true, () => false)) settled.current = current
        void announceScope(current)
      }
      setVerified(true)
      return
    }
    if (current) drop()
    // A failed purge leaves the previous user's data under their own scope, which this one never reads.
    if (remembered && remembered !== identity.user) {
      await purgeOfflineData({ user: remembered, keep: isOutboxKey }).catch(() => undefined)
    }
    rememberLastUser(identity.user)
    const next = await activateScope(idbStore, ORIGIN, identity.user)
    if (await adoptLegacy(next).then(() => true, () => false)) settled.current = next
    // If both the purge above and this write fail, the service worker keeps the previous scope's image
    // cache name until the next successful announce. Image responses only, keyed by URL; accepted as rare.
    void announceScope(next)
    activeRef.current = next
    setActive(next)
    setVerified(true)
  }), [drop, serially])

  const check = useCallback(async () => apply(await whoIsSignedIn()), [apply])
  // Coming back on screen: in the app, visibilitychange and appResumed fire together, so one /api/me at a time.
  const checking = useRef<Promise<void> | null>(null)
  const recheck = useCallback(() => {
    checking.current ??= check().finally(() => {
      checking.current = null
    })
  }, [check])

  const purgedElsewhere = useCallback(() => {
    void serially(async () => {
      if (activeRef.current) drop()
    }).then(check)
  }, [check, drop, serially])

  useEffect(() => {
    void check()
    window.addEventListener('online', check)
    const stop = onPurgedElsewhere(purgedElsewhere)
    return () => {
      window.removeEventListener('online', check)
      stop()
    }
  }, [check, purgedElsewhere])

  // Until the server has confirmed a user, ask again whenever the page or the app comes back on screen.
  useEffect(() => {
    if (active && verified) return
    const offVisibility = subscribePageVisibility(() => {
      if (isPageVisible()) recheck()
    })
    const offResumed = on('appResumed', recheck)
    return () => {
      offVisibility()
      offResumed()
    }
  }, [active, verified, recheck])

  useEffect(() => {
    if (!active) return
    const options = persistOptions(client, active, () => {
      if (activeRef.current === active) purgedElsewhere()
    })
    let live = true
    persistQueryClientRestore(options)
      .catch(() => undefined)
      .finally(() => {
        if (!live) return
        subscription.current = persistQueryClientSubscribe(options)
        // Queries that settled before the user was confirmed would otherwise wait for the next change.
        void persistQueryClientSave(options).catch(() => undefined)
      })
    return () => {
      live = false
      subscription.current?.()
      subscription.current = undefined
    }
  }, [client, active, purgedElsewhere])

  const store = useMemo(() => active && {
    scope: active.scope,
    user: active.user,
    read: <T,>(name: string) => idbGet<T>(scopedKey(active.scope, name)),
    write: async (name: string, value: unknown) => {
      const written = await writeScoped(idbStore, active, scopedKey(active.scope, name), value)
      if (!written && activeRef.current === active) purgedElsewhere()
      return written
    },
    ownerSignedIn: async () => {
      const identity = await whoIsSignedIn()
      void apply(identity)
      return typeof identity === 'object' && identity.user === active.user
    },
  }, [active, apply, purgedElsewhere])

  const signedIn = useCallback((user: string) => void apply({ user }), [apply])
  const signedOut = useCallback(() => void apply('signed-out'), [apply])
  const value = useMemo(
    () => ({ scope: active?.scope ?? null, verified, store, signedIn, signedOut }),
    [active, verified, store, signedIn, signedOut],
  )
  return (
    <QueryClientProvider client={client}>
      <OfflineScopeContext.Provider value={value}>{children}</OfflineScopeContext.Provider>
    </QueryClientProvider>
  )
}
