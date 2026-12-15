import i18n from 'i18next'
import { initReactI18next, useTranslation } from 'react-i18next'

import en from '@/locales/en'
import he from '@/locales/he'
import { dirFor, initialLanguage, queryLanguage } from '@/lib/language'
import { isNativeApp } from '@/lib/native/app-mode'
import { platform } from '@/lib/platform'

export { dirFor }

export const LANGUAGES = [
  { code: 'he', label: 'עברית', dir: 'rtl' },
  { code: 'en', label: 'English', dir: 'ltr' },
] as const
export type Language = (typeof LANGUAGES)[number]['code']

const STORAGE_KEY = 'lang'
// In the app, the app's settings own the language, so nothing is saved for it.
const appMode = isNativeApp()

function save(lang: string) {
  if (appMode) return
  try {
    localStorage.setItem(STORAGE_KEY, lang)
  } catch {
    // Not persisted; the choice still holds for this tab.
  }
}

function startLanguage(): Language {
  let stored: string | null = null
  try {
    stored = localStorage.getItem(STORAGE_KEY)
  } catch {
    // Private mode: fall through to the browser language.
  }
  // oxlint-disable-next-line no-restricted-properties -- read once, not navigation: the first load's ?lang= picks the language
  const search = window.location.search
  const lang = initialLanguage({
    search,
    stored,
    browserLanguages: navigator.languages ?? [navigator.language],
    appMode,
  })
  // A ?lang= link is an explicit choice: a browser keeps it for later visits.
  if (queryLanguage(search)) save(lang)
  return lang
}

function applyDocument(lang: string) {
  document.documentElement.lang = lang
  document.documentElement.dir = dirFor(lang)
}

void i18n.use(initReactI18next).init({
  resources: { en: { translation: en }, he: { translation: he } },
  lng: startLanguage(),
  fallbackLng: 'en',
  interpolation: { escapeValue: false },
  returnNull: false,
})

applyDocument(i18n.language)
i18n.on('languageChanged', (lang) => {
  applyDocument(lang)
  // The app holds this device's push subscription; a browser has none.
  platform.push.syncLanguage(lang)
  save(lang)
})

export function useDirection(): 'rtl' | 'ltr' {
  const { i18n: instance } = useTranslation()
  return dirFor(instance.language)
}

export default i18n
