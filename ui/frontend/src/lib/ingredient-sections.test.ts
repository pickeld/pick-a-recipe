import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { NEW_SECTION_TITLE, addIngredient, addSection, groupIngredients, renameSection } from './ingredient-sections.ts'

const row = (food: string, section?: string) => ({ food, quantity: '1', unit: '', notes: '', raw: `1 ${food}`, section })

describe('ingredient sections', () => {
  it('groups contiguous rows of the same section', () => {
    const groups = groupIngredients([row('salt'), row('onion', 'Sauce'), row('oil', 'Sauce'), row('onion', 'Marinade')])
    assert.deepEqual(
      groups.map((g) => [g.section, g.start, g.rows.map((r) => r.food)]),
      [['', 0, ['salt']], ['Sauce', 1, ['onion', 'oil']], ['Marinade', 3, ['onion']]],
    )
  })

  it('treats a missing section as no heading', () => {
    const groups = groupIngredients([row('salt'), row('pepper', '')])
    assert.equal(groups.length, 1)
    assert.equal(groups[0].section, '')
    assert.deepEqual(groupIngredients([]), [])
  })

  it('renames only the rows of one run and keeps the other fields', () => {
    const items = [row('onion', 'Sauce'), row('oil', 'Sauce'), row('onion', 'Marinade')]
    const next = renameSection(items, 0, 2, 'Dressing')
    assert.deepEqual(next.map((r) => r.section), ['Dressing', 'Dressing', 'Marinade'])
    assert.equal(next[0].raw, '1 onion')
    assert.equal(items[0].section, 'Sauce')
  })

  it('adds a row to the last section and starts new sections', () => {
    const empty = row('')
    assert.equal(addIngredient([row('onion', 'Sauce')], empty).at(-1)?.section, 'Sauce')
    assert.equal(addIngredient([], empty).at(-1)?.section, '')
    const withSection = addSection([row('salt')], empty)
    assert.equal(withSection.length, 2)
    assert.equal(withSection[1].section, NEW_SECTION_TITLE)
    assert.equal(groupIngredients(withSection).length, 2)
  })

  it('gives each added section its own title so they never merge', () => {
    const empty = row('')
    const twice = addSection(addSection([row('salt')], empty), empty)
    assert.deepEqual(twice.map((r) => r.section ?? ''), ['', NEW_SECTION_TITLE, `${NEW_SECTION_TITLE} 2`])
    assert.equal(groupIngredients(twice).length, 3)
  })
})
