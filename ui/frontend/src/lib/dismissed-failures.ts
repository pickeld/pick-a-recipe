/** Failure notices the user closed on Home, remembered across reloads.

Home lists the last failed imports from the history. The history row stays
until the user deletes it, so a dismissal kept only in memory brought the same
error back on every visit. The keys (`history:<id>`, `job:<id>`) are ids, never
error text, so nothing private is stored.
*/
import type { FailureNotice } from './settings-form.ts'

export const DISMISSED_FAILURES_KEY = 'par.dismissedFailures'
/** Oldest dismissals fall away past this, so the list cannot grow forever. */
export const DISMISSED_FAILURES_MAX = 200

type Store = Pick<Storage, 'getItem' | 'setItem'>

function defaultStore(): Store | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage
  } catch {
    // Storage can be blocked outright (private modes, embedded views).
    return null
  }
}

export function loadDismissedFailures(store: Store | null = defaultStore()): string[] {
  if (!store) return []
  try {
    const parsed: unknown = JSON.parse(store.getItem(DISMISSED_FAILURES_KEY) ?? '[]')
    if (!Array.isArray(parsed)) return []
    return parsed.filter((key): key is string => typeof key === 'string')
  } catch {
    return []
  }
}

/** Saves the list (newest last, capped) and returns what was kept. */
export function saveDismissedFailures(
  keys: readonly string[],
  store: Store | null = defaultStore(),
): string[] {
  // A repeat keeps its newest place, so a key dismissed again outlives older ones.
  const newestFirst = [...new Set([...keys].reverse())]
  const kept = newestFirst.slice(0, DISMISSED_FAILURES_MAX).reverse()
  try {
    store?.setItem(DISMISSED_FAILURES_KEY, JSON.stringify(kept))
  } catch {
    // Full or blocked: the dismissal still holds until the page reloads.
  }
  return kept
}

/** Keys to dismiss when the user closes `notice`.

The same error often fails several imports, and only the first of each text is
shown. Closing it dismisses all of them, or the next copy would take its place.
*/
export function keysToDismiss(
  notice: FailureNotice,
  all: readonly FailureNotice[],
): string[] {
  const message = notice.message.trim()
  const keys = all.filter((item) => item.message.trim() === message).map((item) => item.key)
  return keys.includes(notice.key) ? keys : [...keys, notice.key]
}
