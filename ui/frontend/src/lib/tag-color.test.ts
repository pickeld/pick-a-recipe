import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { TAG_TONE_COUNT, tagTone, tagToneIndex } from './tag-color.ts'

describe('tag colours', () => {
  it('gives a name the same colour every time, whatever its case or padding', () => {
    assert.equal(tagTone('Soup'), tagTone(' soup '))
    assert.equal(tagToneIndex('מרק'), tagToneIndex('מרק'))
  })

  it('spreads names over the palette', () => {
    const names = ['גולאש', 'הונגרי', 'מרק', 'קבנוס', 'Italian', 'Dinner', 'Salad', 'Vegan', 'Quick', 'Dessert']
    const used = new Set(names.map(tagToneIndex))
    assert.ok(used.size >= 4, `only ${used.size} colours`)
    for (const index of used) assert.ok(index >= 0 && index < TAG_TONE_COUNT)
  })
})
