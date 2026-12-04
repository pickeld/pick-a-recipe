import { useLayoutEffect } from 'react'
import { useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

import { titleKey } from '@/lib/route-titles'
import { isNativeApp } from '@/lib/native/app-mode'
import { announcementText, focusMovedSince, isNewScreen, needsAnnouncement, shouldTakeFocus } from '@/lib/route-focus'

const ANNOUNCER_ID = 'route-announcer'

// Module state, so a switch between the bare and the shell routes (two outlets) still counts as a new screen.
let lastPath: string | null = null

/** The one polite live region for screen titles. Mounted once, outside the routes. */
export function RouteAnnouncer() {
  return <div id={ANNOUNCER_ID} aria-live="polite" aria-atomic="true" className="sr-only" />
}

// A screen may render its h1 after the first frame (a lazy chunk, data still loading). It gets until the page
// has been quiet this long, and never longer than the cap; a screen without an h1 gets its title announced.
const QUIET_MS = 400
const MAX_WAIT_MS = 3000

const findHeading = () => document.querySelector<HTMLElement>('main h1') ?? document.querySelector<HTMLElement>('h1')
const focused = () => (document.activeElement === document.body ? null : document.activeElement)

/**
 * Set on <html> to the router's pathname (no basename, so `location.pathname`) once this screen's focus is
 * settled: its h1 focused, or its title announced. The Android app waits for it before the WebView takes input
 * focus (WebPage.focusWhenSettled): Chromium speaks the focused h1 only when focus is already there by then.
 */
const markSettled = (path: string) => document.documentElement.setAttribute('data-route-settled', path)

/**
 * After a new screen paints (in the app, in the frame after visitRendered; on a hidden page, such as the app's
 * standby WebView, once it is shown), moves focus to its h1 and announces its title. Never focuses <main>:
 * TalkBack would read the whole screen. Rules: lib/route-focus.ts.
 */
export function RouteFocus() {
  const { pathname } = useLocation()
  const { t } = useTranslation()
  const title = t(titleKey(pathname))

  useLayoutEffect(() => {
    if (!isNewScreen(lastPath, pathname, isNativeApp())) {
      lastPath = pathname
      // In the app, the same path again (a title change, a remounted outlet) with nothing focused: the native
      // hand-off would find no element and keep the WebView unfocused, so the h1 would never be read.
      const heading = isNativeApp() && focused() === null ? findHeading() : null
      if (heading) {
        if (!heading.hasAttribute('tabindex')) heading.tabIndex = -1
        heading.dataset.routeFocus = ''
        heading.focus({ preventScroll: true })
      }
      markSettled(pathname)
      return
    }
    const before = focused()
    const stops: (() => void)[] = []
    const stop = () => stops.splice(0).forEach((fn) => fn())

    const finish = (target: HTMLElement | null) => {
      stop()
      let heading: string | null = null
      const now = focused()
      if (target && !focusMovedSince(before, now) && shouldTakeFocus(now)) {
        if (!target.hasAttribute('tabindex')) target.tabIndex = -1
        target.dataset.routeFocus = ''
        target.focus({ preventScroll: true })
        heading = target.textContent
      }
      const region = document.getElementById(ANNOUNCER_ID)
      if (region && needsAnnouncement(title, heading, isNativeApp())) region.textContent = announcementText(region.textContent ?? '', title)
      markSettled(pathname)
    }

    const start = () => {
      lastPath = pathname
      const ready = findHeading()
      if (ready) return finish(ready)
      let quiet = setTimeout(() => finish(null), QUIET_MS)
      const cap = setTimeout(() => finish(null), MAX_WAIT_MS)
      const observer = new MutationObserver(() => {
        const heading = findHeading()
        if (heading) return finish(heading)
        clearTimeout(quiet)
        quiet = setTimeout(() => finish(null), QUIET_MS)
      })
      observer.observe(document.body, { childList: true, subtree: true })
      stops.push(() => {
        observer.disconnect()
        clearTimeout(quiet)
        clearTimeout(cap)
      })
    }

    const afterFrame = () => {
      const frame = requestAnimationFrame(start)
      stops.push(() => cancelAnimationFrame(frame))
    }
    if (document.visibilityState !== 'hidden') afterFrame()
    else {
      const shown = () => {
        if (document.visibilityState === 'hidden') return
        stop()
        afterFrame()
      }
      document.addEventListener('visibilitychange', shown)
      stops.push(() => document.removeEventListener('visibilitychange', shown))
    }
    return stop
  }, [pathname, title])

  return null
}
