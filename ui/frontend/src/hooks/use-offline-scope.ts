import { createContext, useContext, useEffect } from 'react'
import { useSession } from '@/hooks/use-session'
import { ApiError } from '@/lib/api'

export interface OfflineScopeValue {
  /** Prefix for this user's offline keys, or null until a user is known. */
  scope: string | null
  /** True once the server has confirmed that user in this page; false while it could not be asked. */
  verified: boolean
  signedIn: (user: string) => void
  signedOut: () => void
}

export const OfflineScopeContext = createContext<OfflineScopeValue>({
  scope: null,
  verified: false,
  signedIn: () => {},
  signedOut: () => {},
})

export const useOfflineScope = () => useContext(OfflineScopeContext)

/** Tells the offline cache what /api/me says later on: another user, or a 401. Only for screens that need a session. */
export function useOfflineSession() {
  const { data, error } = useSession()
  const { signedIn, signedOut } = useContext(OfflineScopeContext)
  const user = data?.user
  const expired = error instanceof ApiError && error.status === 401
  useEffect(() => {
    if (user) signedIn(user)
  }, [user, signedIn])
  useEffect(() => {
    if (expired) signedOut()
  }, [expired, signedOut])
}
