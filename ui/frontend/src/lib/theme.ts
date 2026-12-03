// Light or dark theme. A choice the user made with the toggle is stored and
// always wins. Without one, the theme follows the system's
// prefers-color-scheme and keeps following it until the user picks one.
//
// index.html applies the same rule in an inline script before first paint;
// keep the two in step (theme.test.ts checks the key and colors).

export type Theme = 'dark' | 'light'

export const THEME_STORAGE_KEY = 'pick-a-recipe-theme'
export const DARK_QUERY = '(prefers-color-scheme: dark)'

// The --background token of each theme in index.css, as hex.
// oklch(1 0 0) is #ffffff; oklch(0.145 0 0) is #0a0a0a.
export const THEME_COLORS: Record<Theme, string> = { light: '#ffffff', dark: '#0a0a0a' }

type Store = Pick<Storage, 'getItem' | 'setItem'>
type Media = Pick<MediaQueryList, 'matches' | 'addEventListener' | 'removeEventListener'>

export interface ThemeEnv {
  store?: Store
  matchMedia?: (query: string) => Media
  /** Where `storage` events arrive: a choice made in another tab or WebView of this origin. */
  events?: Pick<Window, 'addEventListener' | 'removeEventListener'>
}

export function readStoredTheme(store: Store | undefined): Theme | null {
  try {
    const value = store?.getItem(THEME_STORAGE_KEY)
    return value === 'dark' || value === 'light' ? value : null
  } catch {
    return null
  }
}

/** Without matchMedia the app stays dark, its original default. */
function systemTheme(media: Media | undefined): Theme {
  return !media || media.matches ? 'dark' : 'light'
}

/** A store for useSyncExternalStore: getTheme, setTheme, subscribe. */
export function createThemeStore(env: ThemeEnv) {
  let stored = readStoredTheme(env.store)
  let media: Media | undefined
  try {
    media = env.matchMedia?.(DARK_QUERY)
  } catch {
    media = undefined
  }
  const listeners = new Set<() => void>()
  const notify = () => listeners.forEach((listener) => listener())
  const onSystemChange = () => {
    if (stored === null) notify()
  }
  // Each app tab is its own WebView: a pick in one must reach the others without a reload.
  const onStorage = (event: Event) => {
    const key = (event as StorageEvent).key
    if (key !== THEME_STORAGE_KEY && key !== null) return
    const next = readStoredTheme(env.store)
    if (next === stored) return
    stored = next
    notify()
  }

  return {
    getTheme: (): Theme => stored ?? systemTheme(media),
    setTheme(theme: Theme) {
      stored = theme
      try {
        env.store?.setItem(THEME_STORAGE_KEY, theme)
      } catch {
        // Storage refused: the choice holds for this page only.
      }
      notify()
    },
    subscribe(listener: () => void) {
      if (listeners.size === 0) {
        media?.addEventListener('change', onSystemChange)
        env.events?.addEventListener('storage', onStorage)
      }
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
        if (listeners.size === 0) {
          media?.removeEventListener('change', onSystemChange)
          env.events?.removeEventListener('storage', onStorage)
        }
      }
    },
  }
}

export function applyTheme(doc: Document, theme: Theme) {
  const root = doc.documentElement
  root.classList.toggle('dark', theme === 'dark')
  root.style.colorScheme = theme
  doc.querySelector('meta[name="theme-color"]')?.setAttribute('content', THEME_COLORS[theme])
}
