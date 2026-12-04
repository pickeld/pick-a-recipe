import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { formatServerAge, formatServerTime, parseServerTime, uiLocale } from './date-format.ts'

const OPTIONS = { dateStyle: 'medium', timeStyle: 'short' } as const

describe('parseServerTime', () => {
  it('reads a zoneless SQLite timestamp as UTC', () => {
    assert.equal(parseServerTime('2026-07-15 12:00:00').toISOString(), '2026-07-15T12:00:00.000Z')
  })

  it('keeps an explicit zone', () => {
    assert.equal(parseServerTime('2026-07-15T12:00:00+03:00').toISOString(), '2026-07-15T09:00:00.000Z')
    assert.equal(parseServerTime('2026-07-15T12:00:00Z').toISOString(), '2026-07-15T12:00:00.000Z')
  })
})

describe('formatServerTime', () => {
  it('formats in the UI language, not the browser locale', () => {
    const date = new Date('2026-07-15T12:00:00Z')
    assert.equal(formatServerTime('2026-07-15 12:00:00', 'he'), date.toLocaleString('he-IL', OPTIONS))
    assert.equal(formatServerTime('2026-07-15 12:00:00', 'en'), date.toLocaleString('en-GB', OPTIONS))
    assert.doesNotMatch(formatServerTime('2026-07-15 12:00:00', 'he'), /AM|PM/)
    assert.match(formatServerTime('2026-07-15 12:00:00', 'he'), /[\u0590-\u05FF]/)
  })

  it('returns the raw text when it does not parse, and nothing for no value', () => {
    assert.equal(formatServerTime('soon', 'he'), 'soon')
    assert.equal(formatServerTime(null, 'he'), '')
  })
})

describe('formatServerAge', () => {
  const now = Date.parse('2026-07-15T12:00:00Z')

  it('says how long ago in the UI language', () => {
    assert.equal(formatServerAge('2026-07-15 11:55:00', 'en', now), '5 min ago')
    assert.match(formatServerAge('2026-07-15 11:55:00', 'he', now), /^לפני 5/)
    assert.match(formatServerAge('2026-07-15 11:59:50', 'he', now), /[\u0590-\u05FF]/)
    assert.match(formatServerAge('2026-07-13 12:00:00', 'he', now), /[\u0590-\u05FF]/)
  })

  it('gives a date after a week, and nothing when it does not parse', () => {
    assert.equal(formatServerAge('2026-06-01 12:00:00', 'he', now), new Date('2026-06-01T12:00:00Z').toLocaleDateString('he-IL'))
    assert.equal(formatServerAge('soon', 'en', now), '')
  })
})

describe('uiLocale', () => {
  it('maps the app language to a locale', () => {
    assert.equal(uiLocale('he'), 'he-IL')
    assert.equal(uiLocale('en'), 'en-GB')
    assert.equal(uiLocale(undefined), 'en-GB')
  })
})
