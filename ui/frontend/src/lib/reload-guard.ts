// Allows one automatic reload per tab per window, so a reload that does not
// help cannot loop. Without usable storage it never allows one.

export const RELOAD_KEY = 'par:reloaded-at'
export const RELOAD_WINDOW_MS = 60 * 1000

type Store = Pick<Storage, 'getItem' | 'setItem'>

export function claimReload(store: Store | undefined, now: number): boolean {
  try {
    if (!store) return false
    const age = now - Number(store.getItem(RELOAD_KEY))
    if (age >= 0 && age < RELOAD_WINDOW_MS) return false
    store.setItem(RELOAD_KEY, String(now))
    return true
  } catch {
    return false
  }
}
