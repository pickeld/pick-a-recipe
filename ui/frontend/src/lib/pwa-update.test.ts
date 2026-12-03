import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { createUpdateController, decideUpdate } from './pwa-update.ts'

describe('decideUpdate', () => {
  it('does nothing without a waiting worker', () => {
    assert.equal(decideUpdate({ pending: false, visible: true, timersActive: false }), 'none')
    assert.equal(decideUpdate({ pending: false, visible: false, timersActive: false }), 'none')
  })

  it('prompts a visible tab, timers or not', () => {
    assert.equal(decideUpdate({ pending: true, visible: true, timersActive: false }), 'prompt')
    assert.equal(decideUpdate({ pending: true, visible: true, timersActive: true }), 'prompt')
  })

  it('applies in a hidden tab, but waits while a timer is active', () => {
    assert.equal(decideUpdate({ pending: true, visible: false, timersActive: false }), 'apply')
    assert.equal(decideUpdate({ pending: true, visible: false, timersActive: true }), 'wait')
  })
})

function fake(initial: { visible: boolean; timersActive?: boolean }) {
  const state = { visible: initial.visible, timersActive: initial.timersActive ?? false, prompts: 0, applies: 0 }
  const controller = createUpdateController({
    isVisible: () => state.visible,
    timersActive: () => state.timersActive,
    prompt: () => void (state.prompts += 1),
    apply: () => void (state.applies += 1),
  })
  return { state, controller }
}

describe('createUpdateController', () => {
  it('visible: shows the prompt once and does not apply', () => {
    const { state, controller } = fake({ visible: true })
    controller.needRefresh()
    controller.check()
    controller.needRefresh()
    assert.equal(state.prompts, 1)
    assert.equal(state.applies, 0)
    assert.equal(controller.pending, true)
  })

  it('hidden: applies right away', () => {
    const { state, controller } = fake({ visible: false })
    controller.needRefresh()
    assert.equal(state.applies, 1)
    assert.equal(state.prompts, 0)
    assert.equal(controller.pending, false)
  })

  it('becomes hidden with the update pending: applies once', () => {
    const { state, controller } = fake({ visible: true })
    controller.needRefresh()
    state.visible = false
    controller.check()
    controller.check()
    assert.equal(state.prompts, 1)
    assert.equal(state.applies, 1)
  })

  it('timer active: waits while hidden, applies once the timers are gone', () => {
    const { state, controller } = fake({ visible: false, timersActive: true })
    controller.needRefresh()
    controller.check()
    assert.equal(state.applies, 0)
    assert.equal(controller.pending, true)
    state.timersActive = false
    controller.check()
    assert.equal(state.applies, 1)
  })

  it('ignores checks before an update is waiting', () => {
    const { state, controller } = fake({ visible: false })
    controller.check()
    assert.equal(state.applies, 0)
    assert.equal(state.prompts, 0)
  })
})
