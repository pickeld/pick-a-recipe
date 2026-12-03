import { createContext, useContext, useEffect, useState, useSyncExternalStore } from 'react'

import { reportTheme } from '@/lib/native/chrome'
import { applyTheme, createThemeStore, type Theme } from '@/lib/theme'

interface ThemeContextValue {
  theme: Theme
  setTheme: (theme: Theme) => void
  toggleTheme: () => void
}

const ThemeContext = createContext<ThemeContextValue>({
  theme: 'dark',
  setTheme: () => {},
  toggleTheme: () => {},
})

function browserStorage(): Storage | undefined {
  try {
    return window.localStorage
  } catch {
    return undefined
  }
}

/**
 * Follows the system light/dark setting until the user picks a theme with
 * the toggle; that choice is stored and wins from then on (see lib/theme).
 */
export function ThemeProvider({ children }: { children: React.ReactNode }) {
  const [store] = useState(() =>
    createThemeStore({
      store: browserStorage(),
      matchMedia: typeof window.matchMedia === 'function' ? (q) => window.matchMedia(q) : undefined,
      events: window,
    }),
  )
  const theme = useSyncExternalStore(store.subscribe, store.getTheme)

  useEffect(() => {
    applyTheme(document, theme)
    reportTheme(theme)
  }, [theme])

  const setTheme = store.setTheme
  const toggleTheme = () => setTheme(theme === 'dark' ? 'light' : 'dark')

  return (
    <ThemeContext.Provider value={{ theme, setTheme, toggleTheme }}>
      {children}
    </ThemeContext.Provider>
  )
}

// eslint-disable-next-line react-refresh/only-export-components
export function useTheme() {
  return useContext(ThemeContext)
}
