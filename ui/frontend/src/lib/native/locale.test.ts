import assert from 'node:assert/strict'
import { afterEach, describe, it } from 'node:test'

import { emit, supportsAppEvent } from './bridge.ts'
import { listenForLanguage, resetLocaleBridge, startLocaleBridge, type LocaleTarget } from './locale.ts'

const globals = globalThis as Record<string, unknown>
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')

function stubApp(userAgent: string | null) {
  Object.defineProperty(globalThis, 'navigator', { value: { userAgent: userAgent ?? 'Mozilla/5.0' }, configurable: true, writable: true })
  const posted: Array<{ component: string; event: string; data: Record<string, unknown> }> = []
  const win: Record<string, unknown> = { location: { href: 'https://recipes.example/' }, ParBridge: { postMessage: (json: string) => posted.push(JSON.parse(json)) } }
  win.top = win
  globals.window = win
  return () => posted.filter((m) => m.event === 'localeChanged').map((m) => ({ lang: m.data.lang, dir: m.data.dir }))
}

// Stands in for i18next: changeLanguage notifies its languageChanged listeners.
function fakeI18n(language = 'en'): LocaleTarget & { changes: string[] } {
  const listeners = new Set<(lang: string) => void>()
  const target = {
    language,
    changes: [] as string[],
    changeLanguage(lang: string) {
      target.language = lang
      target.changes.push(lang)
      listeners.forEach((listener) => listener(lang))
    },
    on: (_event: 'languageChanged', listener: (lang: string) => void) => listeners.add(listener),
    off: (_event: 'languageChanged', listener: (lang: string) => void) => listeners.delete(listener),
  }
  return target
}

const stops: Array<() => void> = []
const start = (target: LocaleTarget) => stops.push(listenForLanguage(target), startLocaleBridge(target))

afterEach(() => {
  stops.splice(0).forEach((stop) => stop())
  resetLocaleBridge()
  delete globals.window
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
  else delete globals.navigator
})

describe('supportsAppEvent', () => {
  it('needs a transport and a UA bridge level at the event\'s since', () => {
    stubApp('X PickARecipeApp/1 (android; bridge 1)')
    assert.deepEqual([supportsAppEvent('visitProposed'), supportsAppEvent('localeChanged')], [true, false])
    stubApp('X PickARecipeApp/1 (android; bridge 2)')
    assert.equal(supportsAppEvent('localeChanged'), true)
    delete globals.window
    assert.equal(supportsAppEvent('localeChanged'), false)
  })
})

describe('startLocaleBridge', () => {
  it('at bridge 2, reports the locale once on start and after every change, and follows the language event', () => {
    const reported = stubApp('X PickARecipeApp/1 (android; bridge 2)')
    const i18n = fakeI18n('en')
    start(i18n)
    assert.deepEqual(reported(), [{ lang: 'en', dir: 'ltr' }])
    emit('language', { lang: 'he' })
    assert.equal(i18n.language, 'he')
    assert.deepEqual(reported(), [{ lang: 'en', dir: 'ltr' }, { lang: 'he', dir: 'rtl' }])
    i18n.changeLanguage('en')
    assert.deepEqual(reported().at(-1), { lang: 'en', dir: 'ltr' })
  })

  it('announces only once across restarts, as StrictMode remounts do, and stops listening on cleanup', () => {
    const reported = stubApp('X PickARecipeApp/1 (android; bridge 2)')
    const i18n = fakeI18n('he')
    startLocaleBridge(i18n)()
    stops.push(startLocaleBridge(i18n))
    assert.deepEqual(reported(), [{ lang: 'he', dir: 'rtl' }])
    stops.pop()?.()
    i18n.changeLanguage('en')
    assert.deepEqual(reported(), [{ lang: 'he', dir: 'rtl' }])
    const stop = listenForLanguage(i18n)
    stop()
    emit('language', { lang: 'he' })
    assert.deepEqual(i18n.changes, ['en'])
  })

  it('follows a language event sent before the first render, then announces the new locale', () => {
    const reported = stubApp('X PickARecipeApp/1 (android; bridge 2)')
    const i18n = fakeI18n('en')
    stops.push(listenForLanguage(i18n))
    emit('language', { lang: 'he' })
    assert.deepEqual([i18n.language, reported()], ['he', []])
    stops.push(startLocaleBridge(i18n))
    assert.deepEqual(reported(), [{ lang: 'he', dir: 'rtl' }])
  })

  it('ignores a language event with an unknown or missing lang', () => {
    stubApp('X PickARecipeApp/1 (android; bridge 2)')
    const i18n = fakeI18n('en')
    start(i18n)
    for (const data of [{ lang: 'fr' }, { lang: 'HE' }, {}, { lang: 1 }]) emit('language', data)
    emit('language', 'he')
    assert.deepEqual(i18n.changes, [])
  })

  it('at bridge 1, follows the language event but posts nothing', () => {
    const reported = stubApp('X PickARecipeApp/1 (android; bridge 1)')
    const i18n = fakeI18n('en')
    start(i18n)
    emit('language', { lang: 'he' })
    assert.deepEqual([i18n.changes, reported()], [['he'], []])
  })

  it('does nothing in a browser', () => {
    const reported = stubApp(null)
    const i18n = fakeI18n('en')
    start(i18n)
    emit('language', { lang: 'he' })
    i18n.changeLanguage('he')
    assert.deepEqual([i18n.changes, reported()], [['he'], []])
  })
})
