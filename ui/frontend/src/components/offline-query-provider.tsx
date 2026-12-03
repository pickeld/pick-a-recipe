import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query'
import {
  persistQueryClientRestore, persistQueryClientSave, persistQueryClientSubscribe, type PersistQueryClientOptions,
} from '@tanstack/react-query-persist-client'
import { createAsyncStoragePersister } from '@tanstack/query-async-storage-persister'

import { OfflineScopeContext } from '@/hooks/use-offline-scope'
import {
  PERSIST_MAX_AGE_MS, activateScope, lastGoodData, scopedStorage, shouldPersistKey, type ActiveScope,
} from '@/lib/offline-cache'
import {
  BUSTER, ORIGIN, idbStore, lastUser, onPurgedElsewhere, purgeOfflineData, rememberLastUser, whoIsSignedIn, type Identity,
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
 * and both purge it.
 */
export function OfflineQueryProvider({ client, children }: { client: QueryClient; children: ReactNode }) {
  const [active, setActive] = useState<ActiveScope | null>(null)
  const [verified, setVerified] = useState(false)
  const activeRef = useRef<ActiveScope | null>(null)
  const subscription = useRef<(() => void) | undefined>(undefined)
  const queue = useRef(Promise.resolve())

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
      if (remembered) await purgeOfflineData()
      return
    }
    if (current?.user === identity.user) {
      setVerified(true)
      return
    }
    if (current) drop()
    if (remembered && remembered !== identity.user) await purgeOfflineData({ user: remembered })
    rememberLastUser(identity.user)
    const next = await activateScope(idbStore, ORIGIN, identity.user)
    activeRef.current = next
    setActive(next)
    setVerified(true)
  }), [drop, serially])

  const check = useCallback(async () => apply(await whoIsSignedIn()), [apply])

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

  const signedIn = useCallback((user: string) => void apply({ user }), [apply])
  const signedOut = useCallback(() => void apply('signed-out'), [apply])
  const value = useMemo(
    () => ({ scope: active?.scope ?? null, verified, signedIn, signedOut }),
    [active, verified, signedIn, signedOut],
  )
  return (
    <QueryClientProvider client={client}>
      <OfflineScopeContext.Provider value={value}>{children}</OfflineScopeContext.Provider>
    </QueryClientProvider>
  )
}
