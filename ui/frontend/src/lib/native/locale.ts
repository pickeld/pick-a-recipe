import { dirFor, parseLanguage } from '../language.ts'
import { isNativeApp } from './app-mode.ts'
import { on, post, supportsAppEvent } from './bridge.ts'

type LanguageListener = (lang: string) => void

/** The part of the i18next instance the bridge needs. */
export type LocaleTarget = {
  readonly language: string
  changeLanguage(lang: string): unknown
  on(event: 'languageChanged', listener: LanguageListener): unknown
  off(event: 'languageChanged', listener: LanguageListener): unknown
}

let announced = false

function report(lang: string): void {
  const code = parseLanguage(lang)
  if (code && supportsAppEvent('localeChanged')) post('app', 'localeChanged', { lang: code, dir: dirFor(code) })
}

/**
 * In the app, the app's settings own the language: the `language` event switches the page live, and from
 * bridge 2 the page reports its locale with `localeChanged` once when this first runs (after the first
 * render) and after every change. A browser gets neither. Returns the cleanup.
 */
export function startLocaleBridge(target: LocaleTarget): () => void {
  if (!isNativeApp()) return () => {}
  const stop = on('language', (data) => {
    const lang = parseLanguage((data as Record<string, unknown>).lang)
    if (lang) void target.changeLanguage(lang)
  })
  target.on('languageChanged', report)
  if (!announced) {
    announced = true
    report(target.language)
  }
  return () => {
    stop()
    target.off('languageChanged', report)
  }
}

/** Tests only: lets the next start announce again. */
export function resetLocaleBridge(): void {
  announced = false
}
