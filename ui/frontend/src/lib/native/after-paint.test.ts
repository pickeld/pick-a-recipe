import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { afterPaint, type PaintClock } from './after-paint.ts'

function fakeClock(hidden: boolean) {
  const frames = new Map<number, () => void>()
  const tasks = new Map<number, () => void>()
  let next = 1
  const clock: PaintClock = {
    hidden: () => hidden,
    frame: (fn) => (frames.set(next, fn), next++),
    cancelFrame: (id) => void frames.delete(id),
    later: (fn) => (tasks.set(next, fn), next++) as unknown as ReturnType<typeof setTimeout>,
    cancelLater: (id) => void tasks.delete(id as unknown as number),
  }
  return { clock, frames, tasks }
}

describe('afterPaint', () => {
  it('waits for the next frame on a visible page', () => {
    const { clock, frames, tasks } = fakeClock(false)
    let ran = 0
    afterPaint(() => ran++, clock)
    assert.equal(tasks.size, 0)
    frames.forEach((fn) => fn())
    assert.equal(ran, 1)
  })

  it('uses the next task on a hidden page, which runs no frames', () => {
    const { clock, frames, tasks } = fakeClock(true)
    let ran = 0
    afterPaint(() => ran++, clock)
    assert.equal(frames.size, 0)
    tasks.forEach((fn) => fn())
    assert.equal(ran, 1)
  })

  it('cancels either kind before it runs', () => {
    for (const hidden of [false, true]) {
      const { clock, frames, tasks } = fakeClock(hidden)
      const cancel = afterPaint(() => assert.fail('superseded'), clock)
      cancel()
      assert.equal(frames.size + tasks.size, 0)
    }
  })
})
