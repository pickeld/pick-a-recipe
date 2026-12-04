/**
 * Focus and announcement after a route change, browser and app alike.
 *
 * A screen is new when its pathname differs from the last one shown. A query
 * or hash change (Library's filters) stays on the same screen, so typing in a
 * search field never loses focus.
 *
 * The first screen of a document differs. In the browser it is not new: the
 * browser announces the loaded page itself. In the app it is: every pushed
 * screen may be a fresh WebView document, and nothing announces it, so
 * TalkBack would rest on the native Back button. [shouldTakeFocus] still keeps
 * an `autoFocus` field such as the login form's.
 */
export function isNewScreen(lastPath: string | null, path: string, inApp = false): boolean {
  return lastPath === null ? inApp : lastPath !== path
}

/**
 * True when focus moved on its own while the screen was waiting for its h1:
 * the user tapped something, or the screen focused a field. `null` is the body.
 */
export function focusMovedSince<T>(before: T | null, now: T | null): boolean {
  return now !== null && now !== before
}

type FocusedElement = { tagName: string; isContentEditable?: boolean; closest?(selector: string): unknown }

/**
 * False when the new screen already placed focus on purpose: an editable
 * field (`autoFocus`) or anything inside an open dialog.
 */
export function shouldTakeFocus(active: FocusedElement | null): boolean {
  if (!active) return true
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName) || active.isContentEditable) return false
  return !active.closest?.('[role="dialog"], [role="alertdialog"]')
}

/**
 * A focused heading that already reads the title is announced by the screen reader; a second announcement would
 * repeat it. In the app any focused heading is enough: the native toolbar shows the route's title and the
 * document title names the WebView, so announcing it too makes TalkBack say the title before the heading.
 */
export function needsAnnouncement(title: string, focusedHeading: string | null, inApp = false): boolean {
  if (title === '') return false
  // An empty h1 (a skeleton while data loads) reads nothing, so the title is still announced.
  if (focusedHeading === null || focusedHeading.trim() === '') return true
  return !inApp && focusedHeading.trim() !== title
}

/**
 * Text to write to the live region. A polite region ignores a write of the
 * text it already holds, so a repeated title gets a trailing no-break space.
 */
export function announcementText(current: string, title: string): string {
  return current === title ? `${title} ` : title
}
