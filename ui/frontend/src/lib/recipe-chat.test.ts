import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { ApiError } from './api.ts'
import {
  CHAT_HISTORY_TURNS, CHAT_MESSAGE_MAX, canSend, chatFailure, chatHistory, differsFromStored, ingredientLine, recipeModeId, swapBody,
  undoBody, type SwapProposal, type SwapResult,
} from './recipe-chat.ts'

const butter = { food: 'butter', quantity: '50', unit: 'g', notes: 'melted', section: 'Batter', raw: '50 g butter, melted' }

const swap: SwapProposal = {
  kind: 'swap', ingredient_id: 7, ingredient_position: 1, source: butter, why: 'Dairy free',
  replacement: { food: 'olive oil', quantity: '3', unit: 'tbsp', notes: '', section: 'Batter' },
}

describe('recipe mode route', () => {
  it('is on a recipe page', () => {
    assert.equal(recipeModeId('/library/abc'), 'abc')
    assert.equal(recipeModeId('/library/abc/'), 'abc')
  })
  it('is off in the library, cook mode, the editor, the plan dialog and elsewhere', () => {
    for (const p of ['/library', '/library/', '/library/abc/cook', '/library/abc/edit', '/library/abc/plan', '/', '/planner', '/s/abc', '/library/abc/x/y']) {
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

describe('swapping one row', () => {
  it('shows ingredient lines', () => {
    assert.equal(ingredientLine(butter), '50 g butter, melted')
    assert.equal(ingredientLine(swap.replacement), '3 tbsp olive oil')
  })
  it('apply expects the row the card shows and sends the replacement, without raw', () => {
    assert.deepEqual(swapBody(swap), {
      expected: { food: 'butter', quantity: '50', unit: 'g', notes: 'melted', section: 'Batter' },
      replacement: { food: 'olive oil', quantity: '3', unit: 'tbsp', notes: '', section: 'Batter' },
    })
  })
  it('undo expects what the swap wrote and gives back the old text and links', () => {
    const result: SwapResult = {
      recipe: {} as SwapResult['recipe'],
      applied: { food: 'olive oil', quantity: '3', unit: 'tbsp', notes: '', section: 'Batter', raw: '3 tbsp olive oil' },
      previous: { ...butter, links: [0, 2] },
    }
    assert.deepEqual(undoBody(result), {
      expected: { food: 'olive oil', quantity: '3', unit: 'tbsp', notes: '', section: 'Batter' },
      replacement: { food: 'butter', quantity: '50', unit: 'g', notes: 'melted', section: 'Batter', raw: '50 g butter, melted' },
      links: [0, 2],
    })
  })
})

describe('failures', () => {
  it('tells not configured from a transient 503', () => {
    assert.equal(chatFailure(new ApiError(503, 'x', 'ai_not_configured')), 'unavailable')
    assert.equal(chatFailure(new ApiError(503, 'The AI provider did not answer')), 'transient')
    assert.equal(chatFailure(new ApiError(503, 'x', 'ai_failed')), 'transient')
    assert.equal(chatFailure(new ApiError(502, 'x')), 'transient')
    assert.equal(chatFailure(new TypeError('Failed to fetch')), 'transient')
  })
  it('knows the rate limit, a conflict and other refusals', () => {
    assert.equal(chatFailure(new ApiError(429, 'x')), 'busy')
    assert.equal(chatFailure(new ApiError(409, 'x', 'ingredient_changed')), 'conflict')
    assert.equal(chatFailure(new ApiError(400, 'x')), 'error')
  })
})

describe('the amounts the page shows', () => {
  const stored = { units: 'original' as const, servings: 4, base_servings: 4 }
  it('differ when scaled or converted', () => {
    assert.equal(differsFromStored(stored), false)
    assert.equal(differsFromStored({ ...stored, servings: 8 }), true)
    assert.equal(differsFromStored({ ...stored, units: 'metric' }), true)
    assert.equal(differsFromStored({ units: 'original', servings: null, base_servings: null }), false)
    assert.equal(differsFromStored(undefined), false)
  })
})
