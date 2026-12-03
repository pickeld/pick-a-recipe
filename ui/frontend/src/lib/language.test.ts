import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { dirFor, initialLanguage, parseLanguage, pickLanguage } from './language.ts'

describe('pickLanguage', () => {
  it('keeps a saved choice', () => {
    assert.equal(pickLanguage('he', ['en-US']), 'he')
    assert.equal(pickLanguage('en', ['he-IL']), 'en')
  })

  it('defaults to English for a non-Hebrew browser', () => {
    assert.equal(pickLanguage(null, ['nl-NL', 'en']), 'en')
    assert.equal(pickLanguage(null, ['sw']), 'en')
  })

  it('defaults to Hebrew when the browser prefers it', () => {
    assert.equal(pickLanguage(null, ['he-IL', 'en']), 'he')
    assert.equal(pickLanguage(null, ['iw']), 'he')
  })

  it('falls back to English with no browser languages or a bad saved value', () => {
    assert.equal(pickLanguage(null, []), 'en')
    assert.equal(pickLanguage('fr', []), 'en')
  })
})

describe('initialLanguage', () => {
  const browser = { search: '', stored: null, browserLanguages: ['en-US'], appMode: false }

  it('starts in a valid ?lang= everywhere, over a saved choice and the browser language', () => {
    assert.equal(initialLanguage({ ...browser, search: '?lang=he', stored: 'en' }), 'he')
    assert.equal(initialLanguage({ ...browser, search: '?x=1&lang=en', stored: 'he', browserLanguages: ['he-IL'] }), 'en')
    assert.equal(initialLanguage({ ...browser, search: '?lang=he', appMode: true }), 'he')
  })

  it('ignores an invalid ?lang=', () => {
    assert.equal(initialLanguage({ ...browser, search: '?lang=fr', stored: 'he' }), 'he')
    assert.equal(initialLanguage({ ...browser, search: '?lang=HE' }), 'en')
    assert.equal(initialLanguage({ ...browser, search: '?lang=', browserLanguages: ['he'] }), 'he')
  })

  it('keeps the browser order without ?lang=: saved choice, then browser language', () => {
    assert.equal(initialLanguage({ ...browser, stored: 'he' }), 'he')
    assert.equal(initialLanguage({ ...browser, browserLanguages: ['he-IL'] }), 'he')
  })

  it('in the app, follows the WebView language and ignores a saved choice', () => {
    assert.equal(initialLanguage({ ...browser, appMode: true, stored: 'he' }), 'en')
    assert.equal(initialLanguage({ ...browser, appMode: true, stored: 'en', browserLanguages: ['he-IL'] }), 'he')
  })
})

describe('parseLanguage and dirFor', () => {
  it('accepts only the shipped languages', () => {
    assert.deepEqual(['he', 'en', 'fr', 'HE', '', null, 1, {}].map(parseLanguage), ['he', 'en', null, null, null, null, null, null])
  })

  it('reads Hebrew right to left', () => {
    assert.deepEqual(['he', 'he-IL', 'en'].map(dirFor), ['rtl', 'rtl', 'ltr'])
  })
})
