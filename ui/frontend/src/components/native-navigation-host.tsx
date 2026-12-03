import { useEffect, useLayoutEffect, useRef } from 'react'
import { Outlet, useLocation, useNavigate, useNavigationType } from 'react-router-dom'
import type { Location } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'

import { isNativeApp } from '@/lib/native/app-mode'
import { afterPaint } from '@/lib/native/after-paint'
import { post } from '@/lib/native/bridge'
import { installClickInterceptor, installNavigation, recordHistoryEntry, setBrowserNavigator } from '@/lib/native/navigation'
import { RouteFocus } from '@/components/route-focus'

const fullPath = (location: Location) => location.pathname + location.search + location.hash

/**
 * Same visit as the last one: the same history entry, or a replace to the same URL
 * (a page rewriting its own query, e.g. Library's filters, gets a new key each time).
 */
function sameVisit(last: { key: string; path: string } | null, location: Location, replace: boolean): boolean {
  return last !== null && (last.key === location.key || (replace && last.path === fullPath(location)))
}

/** Mounted once inside the router and outside every Suspense boundary. */
export function NativeNavigationHost() {
  const navigate = useNavigate()
  const location = useLocation()
  const navigationType = useNavigationType()
  const queryClient = useQueryClient()
  const started = useRef<{ key: string; path: string } | null>(null)

  useEffect(() => setBrowserNavigator((path, { replace }) => void navigate(path, { replace })), [navigate])
  useEffect(() => installNavigation({ invalidate: () => queryClient.invalidateQueries() }), [queryClient])
  useEffect(() => installClickInterceptor(document), [])

  // A layout effect, so it always precedes the RenderedMarker frame for the same location.
  useLayoutEffect(() => {
    recordHistoryEntry(fullPath(location), navigationType)
    if (!isNativeApp()) return
    const same = sameVisit(started.current, location, navigationType === 'REPLACE')
    started.current = { key: location.key, path: fullPath(location) }
    if (!same) post('app', 'visitStarted', { path: fullPath(location) })
  }, [location, navigationType])

  return null
}

/**
 * Reports a location once its screen has painted; a superseded location is cancelled before it reports.
 * A hidden page (the app's standby WebView, an off-screen tab) reports on the next task instead.
 */
export function RenderedMarker() {
  const location = useLocation()
  const navigationType = useNavigationType()
  const visit = useRef<{ key: string; path: string; cancel: (() => void) | null } | null>(null)

  useLayoutEffect(() => {
    if (!isNativeApp()) return
    const current = visit.current
    if (current && sameVisit(current, location, navigationType === 'REPLACE')) {
      current.key = location.key // keep any pending report; report nothing new
      return
    }
    current?.cancel?.() // superseded before it painted
    const next = { key: location.key, path: fullPath(location), cancel: null as (() => void) | null }
    next.cancel = afterPaint(() => {
      next.cancel = null
      post('app', 'visitRendered', { path: next.path })
      post('app', 'visitCompleted', { path: next.path })
    })
    visit.current = next
  }, [location, navigationType])

  // On unmount (and StrictMode's rehearsal) drop the pending report and forget the visit.
  useLayoutEffect(
    () => () => {
      visit.current?.cancel?.()
      visit.current = null
    },
    [],
  )

  return null
}

export function RenderedOutlet() {
  return (
    <>
      <Outlet />
      <RenderedMarker />
      {/* After the marker, so in the app its frame runs after visitRendered */}
      <RouteFocus />
    </>
  )
}
