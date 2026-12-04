import { createContext, useContext, useEffect } from 'react'
import { useSession } from '@/hooks/use-session'
import { ApiError } from '@/lib/api'

/** Reads and writes under one user's scope; writes refuse once that user's data has been purged. */
export interface ScopedStore {
  scope: string
  /** The user this scope belongs to. */
  user: string
  read: <T>(name: string) => Promise<T | undefined>
  /** Resolves false once the data was purged; rejects when storage fails. */
  write: (name: string, value: unknown) => Promise<boolean>
  /** True only when the server says this scope's user is signed in now. */
  ownerSignedIn: () => Promise<boolean>
}

export interface OfflineScopeValue {
  /** Prefix for this user's offline keys, or null until a user is known. */
  scope: string | null
  /** True once the server has confirmed that user in this page; false while it could not be asked. */
  verified: boolean
  store: ScopedStore | null
  signedIn: (user: string) => void
  signedOut: () => void
}

export const OfflineScopeContext = createContext<OfflineScopeValue>({
  scope: null,
  verified: false,
  store: null,
  signedIn: () => {},
  signedOut: () => {},
})

export const useOfflineScope = () => useContext(OfflineScopeContext)

/** Tells the offline cache what /api/me says later on: another user, or a 401. Only for screens that need a session. */
export function useOfflineSession() {
  const { data, dataUpdatedAt, error } = useSession()
  const { signedIn, signedOut } = useContext(OfflineScopeContext)
  const user = data?.user
  const expired = error instanceof ApiError && error.status === 401
  // Every fresh answer from the server, not only a new user: an earlier activation may have failed.
  useEffect(() => {
    if (user) signedIn(user)
  }, [user, dataUpdatedAt, signedIn])
  useEffect(() => {
    if (expired) signedOut()
  }, [expired, signedOut])
}
