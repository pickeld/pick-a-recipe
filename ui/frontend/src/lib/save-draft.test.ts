import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { ApiError } from './api.ts'
import { saveWithRetry } from './save-draft.ts'
import { newIdempotencyKey } from './video-upload.ts'

const busy = (wait?: number) => new ApiError(429, 'Sous Chef is still working on your last request', undefined, wait)

describe('saving a Sous Chef draft', () => {
  it('waits Retry-After once and sends again', async () => {
    const waits: number[] = []
    let calls = 0
    const id = await saveWithRetry(async () => {
      if (++calls === 1) throw busy(5)
      return { id: 'r1' }
    }, async (ms) => { waits.push(ms) })
    assert.deepEqual([id, calls, waits], [{ id: 'r1' }, 2, [5000]])
  })

  it('throws a second busy answer, a long wait and any other error without retrying', async () => {
    const never = async () => {}
    let calls = 0
    await assert.rejects(saveWithRetry(async () => { calls++; throw busy(5) }, never), { status: 429 })
    assert.equal(calls, 2)
    calls = 0
    await assert.rejects(saveWithRetry(async () => { calls++; throw busy(120) }, never), { status: 429 })
    await assert.rejects(saveWithRetry(async () => { calls++; throw new ApiError(500, 'x') }, never), { status: 500 })
    assert.equal(calls, 2)
  })

  it('keys with a draft- prefix in the server alphabet', () => {
    assert.match(newIdempotencyKey(undefined, 'draft-'), /^draft-[0-9a-f]{32}$/)
  })
})
