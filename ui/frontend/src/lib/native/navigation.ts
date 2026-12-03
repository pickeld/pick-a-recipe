import { isNativeApp } from './app-mode.ts'
import { on, post, reportListenerError as reportFailure } from './bridge.ts'
import type { VisitProposedPayload } from './bridge-types.ts'
import { closeTopOverlay, closeTransientOverlays } from './overlay-stack.ts'

export type VisitAction = VisitProposedPayload['action']
export type BrowserNavigator = (path: string, options: { replace: boolean }) => void

type ClickLike = Pick<MouseEvent, 'button' | 'metaKey' | 'altKey' | 'ctrlKey' | 'shiftKey' | 'defaultPrevented'>
type ElementLike = { closest(selector: string): ElementLike | null; getAttribute(name: string): string | null; hasAttribute(name: string): boolean }

// Flask serves these; the SPA router must never claim them.
const SERVER_PREFIXES = ['/api', '/auth', '/logout', '/socket.io']

let browserNavigator: BrowserNavigator | null = null

function currentLocation(): Location | undefined {
  return typeof window === 'undefined' ? undefined : window.location
}

export function setBrowserNavigator(fn: BrowserNavigator): () => void {
  browserNavigator = fn
  return () => {
    if (browserNavigator === fn) browserNavigator = null
  }
}

export function isServerPath(pathname: string): boolean {
  return SERVER_PREFIXES.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`))
}

/** The same-origin SPA destination for a root-relative or absolute path, with query and hash, or null. */
export function localPath(raw: unknown): string | null {
  const location = currentLocation()
  if (!location || typeof raw !== 'string' || !raw.startsWith('/') || raw.startsWith('//')) return null
  if ([...raw].some((char) => char === '\\' || char <= ' ' || char === '\u007f')) return null
  let url: URL
  let decoded: string
  try {
    url = new URL(raw, location.origin)
    decoded = decodeURIComponent(url.pathname)
  } catch {
    return null
  }
  // Dot segments can collapse '/..//host' into a protocol-relative '//host'.
  if (url.origin !== location.origin || url.pathname.startsWith('//')) return null
  if (isServerPath(url.pathname) || isServerPath(decoded)) return null
  return url.pathname + url.search + url.hash
}

/** Proposes a visit to the native shell. False in the browser, for non-SPA paths, or when nothing received it. */
export function proposeVisit(path: string, action: VisitAction = 'advance'): boolean {
  if (!isNativeApp()) return false
  const local = localPath(path)
  if (local === null || !post('app', 'visitProposed', { path: local, action })) return false
  closeTransientOverlays()
  return true
}

/** Absolute paths only: outside <Routes>, a relative path would resolve against '/'. `onVisitProposed` runs only when the shell took the visit. */
export function appNavigate(
  path: string,
  { replace = false, onVisitProposed }: { replace?: boolean; onVisitProposed?: () => void } = {},
): void {
  if (proposeVisit(path, replace ? 'replace' : 'advance')) onVisitProposed?.()
  else browserNavigator?.(path, { replace })
}

/**
 * Leaves a modal route for `parent`, the screen it opens over. The app proposes `parent` as a replace, which
 * dismisses its sheet. The browser goes back when the dialog was opened over that screen, else replaces the URL.
 */
export function leaveModalRoute(parent: string, { overBackground }: { overBackground: boolean }): void {
  if (proposeVisit(parent, 'replace')) return
  if (overBackground) window.history.back()
  else browserNavigator?.(parent, { replace: true })
}

/**
 * `leaveModalRoute` for one modal screen, at most once: Escape or Cancel during a pending save, then the save's own
 * close, would otherwise go back twice in the browser and propose twice in the app.
 */
export function modalRouteCloser(parent: string, options: { overBackground: boolean }): () => void {
  let closed = false
  return () => {
    if (closed) return
    closed = true
    leaveModalRoute(parent, options)
  }
}

/** Runs a native `navigate` in this WebView's router. Never proposes it back. */
export function handleNativeNavigate(data: unknown): boolean {
  if (typeof data !== 'object' || data === null) return false
  const { path, action = 'advance' } = data as Record<string, unknown>
  const local = localPath(path)
  if ((action !== 'advance' && action !== 'replace') || local === null || !browserNavigator) return false
  browserNavigator(local, { replace: action === 'replace' })
  return true
}

async function refresh(invalidate: () => Promise<unknown>): Promise<void> {
  try {
    await invalidate()
  } catch (error) {
    reportFailure(error)
  } finally {
    post('app', 'refreshDone', {})
  }
}

export function installNavigation({ invalidate }: { invalidate: () => Promise<unknown> }): () => void {
  if (!isNativeApp()) return () => {}
  const offs = [
    on('navigate', (data) => void handleNativeNavigate(data)),
    on('back', () => void closeTopOverlay()),
    on('refresh', () => void refresh(invalidate)),
  ]
  return () => offs.forEach((off) => off())
}

export function isPlainClick(event: ClickLike): boolean {
  return !event.defaultPrevented && event.button === 0 && !event.metaKey && !event.altKey && !event.ctrlKey && !event.shiftKey
}

/** The SPA path for an anchor's resolved href when it is same-origin, else null. */
export function anchorPath(href: string): string | null {
  const location = currentLocation()
  if (!location) return null
  let url: URL
  try {
    url = new URL(href, location.href)
  } catch {
    return null
  }
  return url.origin === location.origin ? localPath(url.pathname + url.search + url.hash) : null
}

/** The path an unmarked anchor click should propose, or null to leave the click alone. */
export function shouldIntercept(event: ClickLike & { target: unknown }): string | null {
  const location = currentLocation()
  const target = event.target as Partial<ElementLike> | null
  const anchor = location && isPlainClick(event) && typeof target?.closest === 'function' ? target.closest('a[href]') : null
  if (!location || !anchor || anchor.hasAttribute('download') || anchor.hasAttribute('data-app-link')) return null
  if (anchor.closest('[data-native-ignore]')) return null
  const frame = anchor.getAttribute('target')
  const href = anchor.getAttribute('href') ?? ''
  if ((frame && frame !== '_self') || href.startsWith('#')) return null
  let url: URL
  try {
    url = new URL(href, location.href)
  } catch {
    return null
  }
  const here = new URL(location.href)
  if (url.origin !== here.origin) return null
  if (url.hash && url.pathname === here.pathname && url.search === here.search) return null
  return localPath(url.pathname + url.search + url.hash)
}

// Capture phase, so React Router's own <Link> handler sees the click already handled.
export function installClickInterceptor(doc: Pick<Document, 'addEventListener' | 'removeEventListener'>): () => void {
  if (!isNativeApp()) return () => {}
  const listener = (event: Event) => {
    const path = shouldIntercept(event as MouseEvent)
    if (path !== null && proposeVisit(path)) event.preventDefault()
  }
  doc.addEventListener('click', listener, true)
  return () => doc.removeEventListener('click', listener, true)
}

/** Full-page load of /logout, as the sidebar's link does. The app's shell intercepts it as native sign-out. */
export function signOutDocument(): void {
  window.location.assign('/logout')
}
