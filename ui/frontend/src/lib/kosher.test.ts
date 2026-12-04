import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { mixesMeatAndDairy } from './kosher.ts'

describe('mixesMeatAndDairy', () => {
  it('warns on meat with dairy, or a mixed recipe', () => {
    assert.equal(mixesMeatAndDairy(['meat', 'dairy']), true)
    assert.equal(mixesMeatAndDairy(['mixed']), true)
    assert.equal(mixesMeatAndDairy(['parve', 'mixed', null]), true)
  })

  it('never warns on unknown, parve or entries without a recipe', () => {
    assert.equal(mixesMeatAndDairy(['meat', 'unknown']), false)
    assert.equal(mixesMeatAndDairy(['dairy', 'parve', 'unknown']), false)
    assert.equal(mixesMeatAndDairy(['meat', 'meat', null, undefined]), false)
    assert.equal(mixesMeatAndDairy([]), false)
  })
})
