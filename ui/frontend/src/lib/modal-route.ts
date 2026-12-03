import type { Location } from 'react-router-dom'

type ModalRouteState = { backgroundLocation: Location }

/** Link state that opens a modal route as a browser dialog over `location`. The native shell never sees it. */
export function over(location: Location): ModalRouteState {
  return { backgroundLocation: location }
}

/** The screen a modal route was opened over, kept in its history entry; null when the route was loaded directly. */
export function backgroundLocation(state: unknown): Location | null {
  const background = (state as Partial<ModalRouteState> | null | undefined)?.backgroundLocation
  return typeof background?.pathname === 'string' ? background : null
}

/** The screen a modal route opens over: its path without the last segment. */
export function modalParent(pathname: string): string {
  const trimmed = pathname.replace(/\/+$/, '')
  return trimmed.slice(0, trimmed.lastIndexOf('/')) || '/'
}
