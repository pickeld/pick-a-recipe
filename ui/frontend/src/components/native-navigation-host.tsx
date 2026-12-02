import { useEffect, useLayoutEffect, useRef } from 'react'
import { Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'

import { isNativeApp } from '@/lib/native/app-mode'
import { post } from '@/lib/native/bridge'
import { installClickInterceptor, installNavigation, setBrowserNavigator } from '@/lib/native/navigation'

/** Mounted once inside the router and outside every Suspense boundary. */
export function NativeNavigationHost() {
  const navigate = useNavigate()
  const location = useLocation()
  const queryClient = useQueryClient()
  const started = useRef<string | null>(null)

  useEffect(() => setBrowserNavigator((path, { replace }) => void navigate(path, { replace })), [navigate])
  useEffect(() => installNavigation({ invalidate: () => queryClient.invalidateQueries() }), [queryClient])
  useEffect(() => installClickInterceptor(document), [])

  // A layout effect, so it always precedes the RenderedMarker frame for the same location.
  useLayoutEffect(() => {
    if (!isNativeApp() || started.current === location.key) return
    started.current = location.key
    post('app', 'visitStarted', { path: location.pathname + location.search + location.hash })
  }, [location])

  return null
}

/** Reports a location once its screen has painted; a superseded location is cancelled before it reports. */
export function RenderedMarker() {
  const location = useLocation()
  const reported = useRef<string | null>(null)

  useLayoutEffect(() => {
    if (!isNativeApp() || reported.current === location.key) return
    const path = location.pathname + location.search + location.hash
    const frame = requestAnimationFrame(() => {
      reported.current = location.key
      post('app', 'visitRendered', { path })
      post('app', 'visitCompleted', { path })
    })
    return () => cancelAnimationFrame(frame)
  }, [location])

  return null
}

export function RenderedOutlet() {
  return (
    <>
      <Outlet />
      <RenderedMarker />
    </>
  )
}
