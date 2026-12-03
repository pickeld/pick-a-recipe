import { useLayoutEffect } from 'react'
import { useLocation } from 'react-router-dom'
import { useTranslation } from 'react-i18next'

import { titleKey } from '@/lib/route-titles'
import { announcementText, isNewScreen, needsAnnouncement, shouldTakeFocus } from '@/lib/route-focus'

const ANNOUNCER_ID = 'route-announcer'

// Module state, so a switch between the bare and the shell routes (two outlets) still counts as a new screen.
let lastPath: string | null = null

/** The one polite live region for screen titles. Mounted once, outside the routes. */
export function RouteAnnouncer() {
  return <div id={ANNOUNCER_ID} role="status" aria-live="polite" aria-atomic="true" className="sr-only" />
}

function focusTarget(): HTMLElement | null {
  return document.querySelector<HTMLElement>('main h1') ?? document.querySelector<HTMLElement>('h1') ?? document.querySelector<HTMLElement>('main')
}

/**
 * After a new screen paints (in the app, in the frame after visitRendered),
 * moves focus to its h1 and announces its title. Rules: lib/route-focus.ts.
 */
export function RouteFocus() {
  const { pathname } = useLocation()
  const { t } = useTranslation()
  const title = t(titleKey(pathname))

  useLayoutEffect(() => {
    if (!isNewScreen(lastPath, pathname)) {
      lastPath = pathname
      return
    }
    const frame = requestAnimationFrame(() => {
      lastPath = pathname
      let heading: string | null = null
      if (shouldTakeFocus(document.activeElement === document.body ? null : document.activeElement)) {
        const target = focusTarget()
        if (target) {
          if (!target.hasAttribute('tabindex')) target.tabIndex = -1
          target.dataset.routeFocus = ''
          target.focus({ preventScroll: true })
          if (target.tagName === 'H1') heading = target.textContent
        }
      }
      const region = document.getElementById(ANNOUNCER_ID)
      if (region && needsAnnouncement(title, heading)) region.textContent = announcementText(region.textContent ?? '', title)
    })
    return () => cancelAnimationFrame(frame)
  }, [pathname, title])

  return null
}
