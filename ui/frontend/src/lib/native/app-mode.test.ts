import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { afterEach, describe, it } from 'node:test'

import { APP_UA_PATTERN, detect, isNativeApp, nativePlatform } from './app-mode.ts'

const SAFARI = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148'
const CHROME = 'Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36'
const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator')

function setUserAgent(userAgent: string | undefined) {
  const value = userAgent === undefined ? undefined : { userAgent }
  Object.defineProperty(globalThis, 'navigator', { value, configurable: true, writable: true })
}

afterEach(() => {
  if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator)
})

describe('detect', () => {
  it('reads the iOS and Android tokens, keeping the build verbatim', () => {
    assert.deepEqual(detect(`${SAFARI} PickARecipeApp/42 (ios; bridge 1)`), { platform: 'ios', build: '42', bridge: 1 })
    assert.deepEqual(detect(`${CHROME} PickARecipeApp/1.10.0 (android; bridge 3) Hotwire Native Android; Turbo Native Android`), {
      platform: 'android',
      build: '1.10.0',
      bridge: 3,
    })
  })

  it('ignores plain browsers and malformed tokens', () => {
    for (const ua of [
      SAFARI,
      CHROME,
      `${SAFARI} PickARecipeApp/ (ios; bridge 1)`,
      `${SAFARI} PickARecipeApp/1. (ios; bridge 1)`,
      `${SAFARI} PickARecipeApp/1 (windows; bridge 1)`,
      `${SAFARI} PickARecipeApp/1 (ios; bridge x)`,
      `${SAFARI} NotPickARecipeApp/1 (ios; bridge 1)`,
    ]) {
      assert.equal(detect(ua), null, ua)
    }
  })

  it('answers synchronously from the user agent alone, with no transport', () => {
    setUserAgent(`${CHROME} PickARecipeApp/7 (android; bridge 1)`)
    assert.equal(isNativeApp(), true)
    assert.equal(nativePlatform(), 'android')
    setUserAgent(SAFARI)
    assert.equal(isNativeApp(), false)
    assert.equal(nativePlatform(), null)
    setUserAgent(undefined)
    assert.equal(isNativeApp(), false)
    assert.equal(nativePlatform(), null)
  })
})

describe('index.html app-mode script', () => {
  const html = readFileSync(new URL('../../../index.html', import.meta.url), 'utf8')
  const script = /<script>([\s\S]*?)<\/script>/.exec(html)?.[1] ?? ''

  it('uses the same pattern as APP_UA_PATTERN', () => {
    assert.equal(/(\/\\bPickARecipeApp.*\/)\.exec\(/.exec(script)?.[1], APP_UA_PATTERN.toString())
  })

  it('runs inline in the head, before first paint', () => {
    assert.match(script, /PickARecipeApp/)
    assert.ok(html.indexOf(script) + script.length < html.indexOf('</head>'))
  })

  function run(userAgent: string, content = 'width=device-width, initial-scale=1.0') {
    const classes = new Set<string>()
    const root = { classList: { add: (name: string) => classes.add(name) }, dataset: {} as Record<string, string> }
    const viewport = { content }
    const document = {
      documentElement: root,
      querySelector: (selector: string) => (selector === 'meta[name="viewport"]' ? viewport : null),
    }
    new Function('navigator', 'document', script)({ userAgent }, document)
    return { classes: [...classes], dataset: root.dataset, viewport: viewport.content }
  }

  it('marks the document and extends the viewport inside the app', () => {
    assert.deepEqual(run(`${SAFARI} PickARecipeApp/42 (ios; bridge 1)`), {
      classes: ['native-app'],
      dataset: { platform: 'ios' },
      viewport: 'width=device-width, initial-scale=1.0, viewport-fit=cover',
    })
    assert.equal(run(`${CHROME} PickARecipeApp/7 (android; bridge 1)`).dataset.platform, 'android')
  })

  it('does not add viewport-fit twice', () => {
    const content = 'width=device-width, viewport-fit=cover'
    assert.equal(run(`${SAFARI} PickARecipeApp/42 (ios; bridge 1)`, content).viewport, content)
  })

  it('leaves a normal browser untouched', () => {
    assert.deepEqual(run(CHROME), { classes: [], dataset: {}, viewport: 'width=device-width, initial-scale=1.0' })
  })
})
