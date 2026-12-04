import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import type { ShoppingItem } from './kitchen.ts'
import { shoppingListText } from './shopping-text.ts'

const item = (food: string, extra: Partial<ShoppingItem> = {}): ShoppingItem => ({
  id: 1, list_id: 1, food, quantity: null, unit: '', aisle: 'other', checked: false, excluded: false,
  position: 0, note: '', sources: [], manual: true, updated_at: '', ...extra,
})
const labels = { produce: 'ירקות ופירות', dairy: 'מוצרי חלב', pantry: 'מזווה' } as Record<string, string>

describe('shoppingListText', () => {
  it('groups by aisle in the given order and skips what is already handled', () => {
    const text = shoppingListText([
      { aisle: 'produce', items: [item('עגבניות', { quantity: 1.5, unit: 'ק"ג' }), item('לימון', { quantity: 2 })] },
      { aisle: 'dairy', items: [item('חלב', { checked: true }), item('שמנת', { excluded: true })] },
      { aisle: 'pantry', items: [item('קמח', { quantity: 500, unit: 'גרם', note: 'לבן' })] },
    ], { title: 'רשימת קניות', aisle: (a) => labels[a] })
    assert.equal(text, [
      'רשימת קניות',
      'ירקות ופירות:\n- 1.5 ק"ג עגבניות\n- 2 לימון',
      'מזווה:\n- 500 גרם קמח (לבן)',
    ].join('\n\n'))
  })

  it('is empty when nothing is left to buy', () => {
    assert.equal(shoppingListText([{ aisle: 'dairy', items: [item('milk', { checked: true })] }], { title: 'List', aisle: (a) => a }), '')
    assert.equal(shoppingListText([], { title: 'List', aisle: (a) => a }), '')
  })
})
