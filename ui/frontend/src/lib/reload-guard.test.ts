import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { RELOAD_KEY, RELOAD_WINDOW_MS, claimReload } from './reload-guard.ts'

const NOW = 1_764_000_000_000 // a real epoch-ms clock, far from 0

function memory(initial: Record<string, string> = {}) {
  const data = { ...initial }
  return { data, getItem: (k: string) => data[k] ?? null, setItem: (k: string, v: string) => void (data[k] = v) }
}

describe('claimReload', () => {
  it('allows one reload per window, then again after it', () => {
    const store = memory()
    assert.equal(claimReload(store, NOW), true)
    assert.equal(store.data[RELOAD_KEY], String(NOW))
    assert.equal(claimReload(store, NOW + RELOAD_WINDOW_MS - 1), false)
    assert.equal(claimReload(store, NOW + RELOAD_WINDOW_MS), true)
  })

  it('never reloads without usable storage', () => {
    assert.equal(claimReload(undefined, 1), false)
    const throwing = { getItem: () => { throw new Error('denied') }, setItem: () => {} }
    assert.equal(claimReload(throwing, 1), false)
    const readOnly = { getItem: () => null, setItem: () => { throw new Error('quota') } }
    assert.equal(claimReload(readOnly, 1), false)
  })

  it('treats a garbage or future timestamp as no recent reload', () => {
    assert.equal(claimReload(memory({ [RELOAD_KEY]: 'nonsense' }), NOW), true)
    assert.equal(claimReload(memory({ [RELOAD_KEY]: String(NOW + 10_000) }), NOW), true)
  })
})
