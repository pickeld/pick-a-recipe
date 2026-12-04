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

  it('reads one and many naturally in Hebrew, with no number in parentheses', () => {
    assert.equal(formatServerAge('2026-07-15 11:59:00', 'he', now), 'לפני דקה')
    assert.equal(formatServerAge('2026-07-15 11:58:00', 'he', now), 'לפני 2 דקות')
    assert.equal(formatServerAge('2026-07-15 11:55:00', 'he', now), 'לפני 5 דקות')
    assert.equal(formatServerAge('2026-07-15 11:00:00', 'he', now), 'לפני שעה')
    assert.equal(formatServerAge('2026-07-15 10:00:00', 'he', now), 'לפני שעתיים')
    assert.equal(formatServerAge('2026-07-15 07:00:00', 'he', now), 'לפני 5 שעות')
    assert.equal(formatServerAge('2026-07-14 12:00:00', 'he', now), 'אתמול')
    assert.equal(formatServerAge('2026-07-11 12:00:00', 'he', now), 'לפני 4 ימים')
    assert.equal(formatServerAge('2026-07-15 11:59:50', 'he', now), 'עכשיו')
    for (const minutes of [1, 2, 11, 59]) {
      const stamp = new Date(now - minutes * 60_000).toISOString()
      assert.doesNotMatch(formatServerAge(stamp, 'he', now), /[()]/)
    }
  })

  it('reads one and many in English', () => {
    assert.equal(formatServerAge('2026-07-15 11:59:00', 'en', now), '1 min ago')
    assert.equal(formatServerAge('2026-07-15 11:55:00', 'en', now), '5 min ago')
    assert.equal(formatServerAge('2026-07-15 11:00:00', 'en', now), '1 hr ago')
    assert.equal(formatServerAge('2026-07-15 07:00:00', 'en', now), '5 hr ago')
    assert.equal(formatServerAge('2026-07-14 12:00:00', 'en', now), 'yesterday')
    assert.equal(formatServerAge('2026-07-15 11:59:50', 'en', now), 'now')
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
