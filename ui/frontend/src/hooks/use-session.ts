import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import type { SessionUser } from '@/types'

/**
 * Current Flask session user. Returns null while loading or when logged out.
 * On a 401 the api layer hard-redirects to /login, so a thrown query here is
 * transient in a browser. In the native app it tells the app instead and the
 * page stays put, so the error stays until the app has signed in again.
 */
export function useSession(options: { fresh?: boolean } = {}) {
  return useQuery<SessionUser>({
    queryKey: ['session'],
    queryFn: () => api.me(),
    staleTime: 5 * 60 * 1000,
    retry: false,
    // `fresh` observers refetch on mount and whenever the page becomes visible again, even within staleTime:
    // the session carries server state another WebView can change (Settings sets up the upload targets in
    // its own tab in the app).
    ...(options.fresh ? { refetchOnMount: 'always' as const, refetchOnWindowFocus: 'always' as const } : {}),
  })
}
