import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import type { Ingredient } from './kitchen.ts'
import {
  CHAT_HISTORY_TURNS, CHAT_MESSAGE_MAX, applySwap, canSend, chatHistory, ingredientLine, proposalLine, recipeModeId, undoRows,
  type SwapProposal,
} from './recipe-chat.ts'

const ing = (position: number, food: string, extra: Partial<Ingredient> = {}): Ingredient => ({
  id: position + 1, position, section: '', food, quantity: '', unit: '', notes: '', raw: food, optional: false, scalable: true,
  amount: null, amount_max: null, display_quantity: '', display_unit: '', ...extra,
})

const list = [
  ing(0, 'flour', { quantity: '200', unit: 'g', raw: '200 g flour' }),
  ing(1, 'butter', { quantity: '50', unit: 'g', notes: 'melted', raw: '50 g butter, melted', section: 'Batter', optional: true }),
]

const swap: SwapProposal = {
  kind: 'swap', ingredient_position: 1, new_food: 'olive oil', new_quantity: '3', new_unit: 'tbsp', new_notes: '', why: 'Dairy free',
}

describe('recipe mode route', () => {
  it('is on a recipe page and its plan dialog', () => {
    assert.equal(recipeModeId('/library/abc'), 'abc')
    assert.equal(recipeModeId('/library/abc/'), 'abc')
    assert.equal(recipeModeId('/library/abc/plan'), 'abc')
  })
  it('is off in the library, cook mode, the editor and elsewhere', () => {
    for (const p of ['/library', '/library/', '/library/abc/cook', '/library/abc/edit', '/', '/planner', '/s/abc', '/library/abc/x/y']) {
      assert.equal(recipeModeId(p), null, p)
    }
  })
  it('decodes the id and survives a bad escape', () => {
    assert.equal(recipeModeId('/library/a%20b'), 'a b')
    assert.equal(recipeModeId('/library/%E0%A4%A'), null)
  })
})

describe('messages and history', () => {
  it('sends one line within the server limit', () => {
    assert.equal(canSend(' \n '), false)
    assert.equal(canSend('x'.repeat(CHAT_MESSAGE_MAX)), true)
    assert.equal(canSend('x'.repeat(CHAT_MESSAGE_MAX + 1)), false)
  })
  it('keeps the last turns as role and text', () => {
    const turns = Array.from({ length: 12 }, (_, n) => (n % 2 ? { role: 'assistant' as const, reply: `r${n}` } : { role: 'user' as const, text: `u${n}` }))
    const h = chatHistory(turns)
    assert.equal(h.length, CHAT_HISTORY_TURNS)
    assert.deepEqual(h[0], { role: 'user', text: 'u4' })
    assert.deepEqual(h[7], { role: 'assistant', text: 'r11' })
  })
})

describe('applying a swap', () => {
  it('shows ingredient and proposal lines', () => {
    assert.equal(ingredientLine(list[1]), '50 g butter, melted')
    assert.equal(proposalLine(swap), '3 tbsp olive oil')
  })
  it('replaces one row, keeps the rest and the section, drops the old raw text', () => {
    const rows = applySwap(list, swap, 'butter')
    assert.ok(rows)
    assert.equal(rows.length, 2)
    assert.deepEqual(rows[0], { raw: '200 g flour', section: '', food: 'flour', quantity: '200', unit: 'g', notes: '', optional: false, scalable: true })
    assert.deepEqual(rows[1], { raw: '', section: 'Batter', food: 'olive oil', quantity: '3', unit: 'tbsp', notes: '', optional: true })
  })
  it('refuses when the recipe changed under the card', () => {
    assert.equal(applySwap(list, swap, 'margarine'), null)
    assert.equal(applySwap(list, { ...swap, ingredient_position: 5 }, 'butter'), null)
    assert.equal(applySwap([], swap, 'butter'), null)
  })
  it('undo restores every row as it was', () => {
    const before = undoRows(list)
    assert.deepEqual(before[1], { raw: '50 g butter, melted', section: 'Batter', food: 'butter', quantity: '50', unit: 'g', notes: 'melted', optional: true, scalable: true })
    assert.deepEqual(list[1].food, 'butter')
  })
})
