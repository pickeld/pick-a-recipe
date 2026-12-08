import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import {
  DISMISSED_FAILURES_KEY,
  DISMISSED_FAILURES_MAX,
  keysToDismiss,
  loadDismissedFailures,
  saveDismissedFailures,
} from './dismissed-failures.ts'
import { visibleFailureNotices } from './settings-form.ts'

function memoryStore(initial?: string) {
  const data = new Map<string, string>()
  if (initial !== undefined) data.set(DISMISSED_FAILURES_KEY, initial)
  return {
    getItem: (key: string) => data.get(key) ?? null,
    setItem: (key: string, value: string) => void data.set(key, value),
  }
}

describe('dismissed failures storage', () => {
  it('comes back after a reload', () => {
    const store = memoryStore()
    saveDismissedFailures(['history:7', 'job:2'], store)
    assert.deepEqual(loadDismissedFailures(store), ['history:7', 'job:2'])
  })

  it('reads nothing from a missing, broken or foreign value', () => {
    assert.deepEqual(loadDismissedFailures(memoryStore()), [])
    assert.deepEqual(loadDismissedFailures(memoryStore('{nope')), [])
    assert.deepEqual(loadDismissedFailures(memoryStore('{"a":1}')), [])
    assert.deepEqual(loadDismissedFailures(memoryStore('["a", 3, null]')), ['a'])
    assert.deepEqual(loadDismissedFailures(null), [])
  })

  it('survives a store that refuses to write', () => {
    const full = {
      getItem: () => null,
      setItem: () => {
        throw new Error('QuotaExceededError')
      },
    }
    assert.deepEqual(saveDismissedFailures(['history:1'], full), ['history:1'])
    assert.deepEqual(saveDismissedFailures(['history:1'], null), ['history:1'])
  })

  it('drops the oldest keys past the cap and repeats', () => {
    const keys = Array.from({ length: DISMISSED_FAILURES_MAX + 5 }, (_, i) => `history:${i}`)
    const kept = saveDismissedFailures([...keys, 'history:10'], memoryStore())
    assert.equal(kept.length, DISMISSED_FAILURES_MAX)
    assert.equal(kept.at(-1), 'history:10')
    assert.equal(kept.includes('history:0'), false)
  })
})

describe('keysToDismiss', () => {
  const message = "Error: Provider 'OpenRouter' has no model name set."
  const all = [
    { key: 'history:9', message },
    { key: 'history:8', message: `  ${message}` },
    { key: 'history:7', message: 'ffmpeg failed' },
  ]

  it('takes every copy of the same error with it, so the next one cannot appear', () => {
    const keys = keysToDismiss(all[0], all)
    assert.deepEqual(keys, ['history:9', 'history:8'])
    assert.deepEqual(visibleFailureNotices(all, [], keys), [{ key: 'history:7', message: 'ffmpeg failed' }])
  })

  it('includes the notice itself when it is not in the list', () => {
    assert.deepEqual(keysToDismiss({ key: 'job:1', message: 'x' }, []), ['job:1'])
  })
})
