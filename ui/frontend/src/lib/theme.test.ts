import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, it } from 'node:test'

import { DARK_QUERY, THEME_COLORS, THEME_STORAGE_KEY, applyTheme, createThemeStore } from './theme.ts'

function memory(initial: Record<string, string> = {}) {
  const data = { ...initial }
  return { data, getItem: (k: string) => data[k] ?? null, setItem: (k: string, v: string) => void (data[k] = v) }
}

/** A fake matchMedia for DARK_QUERY whose result the test can flip. */
function system(dark: boolean) {
  const listeners = new Set<() => void>()
  const media = {
    matches: dark,
    addEventListener: (_: string, l: () => void) => void listeners.add(l),
    removeEventListener: (_: string, l: () => void) => void listeners.delete(l),
  }
  return {
    listeners,
    matchMedia: (query: string) => {
      assert.equal(query, DARK_QUERY)
      return media as unknown as MediaQueryList
    },
    set(next: boolean) {
      media.matches = next
      listeners.forEach((l) => l())
    },
  }
}

describe('createThemeStore', () => {
  it('follows the system setting when nothing is stored, including a live change', () => {
    const sys = system(false)
    const store = createThemeStore({ store: memory(), matchMedia: sys.matchMedia })
    assert.equal(store.getTheme(), 'light')

    let notified = 0
    const unsubscribe = store.subscribe(() => notified++)
    sys.set(true)
    assert.equal(store.getTheme(), 'dark')
    assert.equal(notified, 1)
    sys.set(false)
    assert.equal(store.getTheme(), 'light')
    assert.equal(notified, 2)

    unsubscribe()
    assert.equal(sys.listeners.size, 0)
  })

  it('takes a choice made in another tab, and stops following the system', () => {
    const sys = system(false)
    const mem = memory()
    const handlers = new Set<(e: Event) => void>()
    const events = {
      addEventListener: (_: string, h: (e: Event) => void) => void handlers.add(h),
      removeEventListener: (_: string, h: (e: Event) => void) => void handlers.delete(h),
    } as unknown as Window
    const store = createThemeStore({ store: mem, matchMedia: sys.matchMedia, events })
    let notified = 0
    const unsubscribe = store.subscribe(() => notified++)
    const fire = (key: string | null) => handlers.forEach((h) => h({ key } as unknown as Event))

    fire('unrelated')
    assert.equal(notified, 0)
    mem.data[THEME_STORAGE_KEY] = 'dark'
    fire(THEME_STORAGE_KEY)
    assert.equal(store.getTheme(), 'dark')
    assert.equal(notified, 1)
    sys.set(false)
    assert.equal(store.getTheme(), 'dark')
    assert.equal(notified, 1)

    delete mem.data[THEME_STORAGE_KEY]
    fire(null)
    assert.equal(store.getTheme(), 'light')

    unsubscribe()
    assert.equal(handlers.size, 0)
  })

  it('lets a stored choice override the system setting', () => {
    const sys = system(true)
    const store = createThemeStore({ store: memory({ [THEME_STORAGE_KEY]: 'light' }), matchMedia: sys.matchMedia })
    assert.equal(store.getTheme(), 'light')
    let notified = 0
    store.subscribe(() => notified++)
    sys.set(false)
    sys.set(true)
    assert.equal(store.getTheme(), 'light')
    assert.equal(notified, 0)
  })

  it('stores an explicit pick and stops following the system after it', () => {
    const sys = system(false)
    const mem = memory()
    const store = createThemeStore({ store: mem, matchMedia: sys.matchMedia })
    let notified = 0
    store.subscribe(() => notified++)
    store.setTheme('dark')
    assert.equal(mem.data[THEME_STORAGE_KEY], 'dark')
    assert.equal(notified, 1)
    sys.set(false)
    assert.equal(store.getTheme(), 'dark')
    assert.equal(notified, 1)
  })

  it('ignores an unknown stored value and survives missing storage or matchMedia', () => {
    const sys = system(false)
    assert.equal(createThemeStore({ store: memory({ [THEME_STORAGE_KEY]: 'blue' }), matchMedia: sys.matchMedia }).getTheme(), 'light')
    const throwing = { getItem: () => { throw new Error('denied') }, setItem: () => { throw new Error('denied') } }
    const store = createThemeStore({ store: throwing, matchMedia: sys.matchMedia })
    assert.equal(store.getTheme(), 'light')
    store.setTheme('dark')
    assert.equal(store.getTheme(), 'dark')
    assert.equal(createThemeStore({}).getTheme(), 'dark')
  })
})

describe('applyTheme', () => {
  it('sets the dark class, color-scheme and theme-color meta', () => {
    const classes = new Set<string>()
    const meta = { content: '', setAttribute: (_: string, v: string) => void (meta.content = v) }
    const doc = {
      documentElement: {
        classList: { toggle: (c: string, on: boolean) => void (on ? classes.add(c) : classes.delete(c)) },
        style: { colorScheme: '' },
      },
      querySelector: () => meta,
    }
    applyTheme(doc as unknown as Document, 'light')
    assert.equal(classes.has('dark'), false)
    assert.equal(doc.documentElement.style.colorScheme, 'light')
    assert.equal(meta.content, THEME_COLORS.light)
    applyTheme(doc as unknown as Document, 'dark')
    assert.equal(classes.has('dark'), true)
    assert.equal(meta.content, THEME_COLORS.dark)
  })
})

describe('index.html pre-paint script', () => {
  const html = readFileSync(new URL('../../index.html', import.meta.url), 'utf8')
  const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]).find((s) => s.includes('prefers-color-scheme')) ?? ''

  function run(stored: string | null, dark: boolean | null) {
    const classes = new Set<string>()
    const root = {
      classList: { toggle: (c: string, on: boolean) => void (on ? classes.add(c) : classes.delete(c)) },
      style: { colorScheme: '' },
    }
    const meta = { content: '#0a0a0a' }
    const document = { documentElement: root, querySelector: (sel: string) => (sel === 'meta[name="theme-color"]' ? meta : null) }
    const localStorage = { getItem: (k: string) => (k === THEME_STORAGE_KEY ? stored : null) }
    const matchMedia = dark === null ? undefined : (q: string) => ({ matches: q === DARK_QUERY && dark })
    new Function('localStorage', 'matchMedia', 'document', script)(localStorage, matchMedia, document)
    const theme = classes.has('dark') ? 'dark' : 'light'
    assert.equal(root.style.colorScheme, theme)
    assert.equal(meta.content, THEME_COLORS[theme])
    return theme
  }

  it('runs inline in the head, before first paint', () => {
    assert.ok(script)
    assert.ok(html.indexOf(script) + script.length < html.indexOf('</head>'))
  })

  it('applies the same rule as createThemeStore', () => {
    for (const stored of [null, 'dark', 'light', 'blue']) {
      for (const dark of [true, false, null]) {
        const sys = dark === null ? undefined : system(dark).matchMedia
        const expected = createThemeStore({ store: memory(stored ? { [THEME_STORAGE_KEY]: stored } : {}), matchMedia: sys }).getTheme()
        assert.equal(run(stored, dark), expected, `stored=${stored} systemDark=${dark}`)
      }
    }
  })

  it('matches the --background tokens in index.css', () => {
    const css = readFileSync(new URL('../index.css', import.meta.url), 'utf8')
    assert.match(css, /:root\s*\{[^}]*--background: oklch\(1 0 0\);/)
    assert.match(css, /\.dark\s*\{[^}]*--background: oklch\(0\.145 0 0\);/)
  })
})
