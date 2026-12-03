type KeyLike = { defaultPrevented: boolean; target: EventTarget | null }
type Closest = { closest(selector: string): unknown }

// Radix renders sheets, dialogs and alert dialogs with these roles.
const OVERLAY = '[role="dialog"], [role="alertdialog"]'

/**
 * Whether a window-level page shortcut should act on this key press. Not when an overlay already handled it
 * (Radix closes a sheet or dialog on Escape and prevents the default) or when focus is inside an open overlay.
 */
export function isPageShortcut(event: KeyLike): boolean {
  if (event.defaultPrevented) return false
  const target = event.target as Partial<Closest> | null
  return typeof target?.closest !== 'function' || !target.closest(OVERLAY)
}
