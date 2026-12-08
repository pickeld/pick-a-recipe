import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import { historyIdsOf, keysToDismiss } from './dismissed-failures.ts'
import { visibleFailureNotices } from './settings-form.ts'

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

describe('historyIdsOf', () => {
  it('keeps only history ids, which are the ones saved on the server', () => {
    assert.deepEqual(historyIdsOf(['history:9', 'job:abc', 'history:x', 'history:12']), [9, 12])
  })
})
