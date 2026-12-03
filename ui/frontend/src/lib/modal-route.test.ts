import assert from 'node:assert/strict'
import { describe, it } from 'node:test'
import type { Location } from 'react-router-dom'

import { backgroundLocation, modalParent, over } from './modal-route.ts'

const recipe: Location = { pathname: '/library/7', search: '?servings=2', hash: '', state: null, key: 'k1' }

describe('modal routes', () => {
  it('round-trips the background location through link state', () => {
    assert.equal(backgroundLocation(over(recipe)), recipe)
  })

  it('finds no background in missing or foreign state', () => {
    for (const state of [undefined, null, 'x', 3, {}, { backgroundLocation: null }, { backgroundLocation: { pathname: 7 } }]) {
      assert.equal(backgroundLocation(state), null, JSON.stringify(state))
    }
  })

  it('opens over the path without its last segment', () => {
    assert.equal(modalParent('/library/7/edit'), '/library/7')
    assert.equal(modalParent('/library/7/plan/'), '/library/7')
    assert.equal(modalParent('/edit'), '/')
  })
})
