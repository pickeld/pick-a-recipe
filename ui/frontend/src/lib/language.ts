export type Language = 'he' | 'en'

/** `value` when it names a language the app ships, otherwise null. */
export function parseLanguage(value: unknown): Language | null {
  return value === 'he' || value === 'en' ? value : null
}

export function dirFor(lang: string): 'rtl' | 'ltr' {
  return lang.startsWith('he') ? 'rtl' : 'ltr'
}

/** A saved choice wins; otherwise Hebrew only when the browser prefers it, English for everyone else. */
export function pickLanguage(stored: string | null, browserLanguages: readonly string[]): Language {
  const saved = parseLanguage(stored)
  if (saved) return saved
  const preferred = (browserLanguages[0] ?? '').toLowerCase()
  return preferred.startsWith('he') || preferred.startsWith('iw') ? 'he' : 'en'
}

export type LanguageSources = {
  /** The page URL's query string, e.g. `?lang=he`. */
  search: string
  stored: string | null
  browserLanguages: readonly string[]
  appMode: boolean
}

/** A valid `?lang=` in the query string, otherwise null. */
export function queryLanguage(search: string): Language | null {
  return parseLanguage(new URLSearchParams(search).get('lang'))
}

/**
 * The language a page starts in: a valid `?lang=` first, everywhere. Then, in a browser, the saved choice and
 * the browser language; in the app, only the WebView language, which the app sets to its own. The app's
 * settings own the language there, so a choice saved by an earlier browser session must not override it.
 */
export function initialLanguage({ search, stored, browserLanguages, appMode }: LanguageSources): Language {
  return queryLanguage(search) ?? pickLanguage(appMode ? null : stored, browserLanguages)
}
