import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { formatDeviceDate } from './devices.ts'

// Mid-year and mid-month, so no machine timezone can move it to another year.
const SECONDS = 1_689_422_400 // 2023-07-15T12:00:00Z
const OPTIONS = { dateStyle: 'medium', timeStyle: 'short' } as const

describe('formatDeviceDate', () => {
  it('reads Unix seconds, not milliseconds', () => {
    assert.match(formatDeviceDate(SECONDS, 'en'), /2023/)
    assert.doesNotMatch(formatDeviceDate(SECONDS, 'en'), /1970/)
  })

  it('formats in local time for the UI language', () => {
    const date = new Date(SECONDS * 1000)
    assert.equal(formatDeviceDate(SECONDS, 'en'), date.toLocaleString('en-GB', OPTIONS))
    assert.equal(formatDeviceDate(SECONDS, 'he'), date.toLocaleString('he-IL', OPTIONS))
    assert.match(formatDeviceDate(SECONDS, 'he'), /[\u0590-\u05FF]/)
    assert.doesNotMatch(formatDeviceDate(SECONDS, 'en'), /[\u0590-\u05FF]/)
  })
})
