/**
 * Focus and announcement after a route change, browser and app alike.
 *
 * A screen is new when its pathname differs from the last one shown. A query
 * or hash change (Library's filters) stays on the same screen, so typing in a
 * search field never loses focus. The first screen of a page load is not new:
 * the browser, or the native app, announces the document itself, and moving
 * focus there would undo an `autoFocus` field such as the login form's.
 */
export function isNewScreen(lastPath: string | null, path: string): boolean {
  return lastPath !== null && lastPath !== path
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

/** A focused heading that already reads the title is announced by the screen reader; a second announcement would repeat it. */
export function needsAnnouncement(title: string, focusedHeading: string | null): boolean {
  return title !== '' && focusedHeading?.trim() !== title
}

/**
 * Text to write to the live region. A polite region ignores a write of the
 * text it already holds, so a repeated title gets a trailing no-break space.
 */
export function announcementText(current: string, title: string): string {
  return current === title ? `${title} ` : title
}
