import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { EMPTY_FILTER, describeRules, fromSmartFilter, toSmartFilter, type LibraryFilter } from './smart-collections.ts'

const FULL: LibraryFilter = {
  q: '  pasta ',
  sort: 'rating',
  favorites: true,
  maxTime: 30,
  tagStates: { Italian: 'include', Dinner: 'include', Spicy: 'exclude' },
  excludeFoods: ['mushrooms'],
  kosher: 'dairy',
  minRating: 4,
  creator: 'Nonna Kitchen',
  source: 'video',
}

describe('toSmartFilter', () => {
  it('saves every control under its server key', () => {
    assert.deepEqual(toSmartFilter(FULL), {
      q: 'pasta',
      tags: ['Italian', 'Dinner'],
      exclude_tags: ['Spicy'],
      exclude_ingredients: ['mushrooms'],
      max_minutes: 30,
      kosher: 'dairy',
      min_rating: 4,
      favorites: true,
      creator: 'Nonna Kitchen',
      source_kind: 'video',
      sort: 'rating',
    })
  })

  it('keeps within the bounds the server enforces', () => {
    const saved = toSmartFilter({
      ...EMPTY_FILTER,
      sort: 'bogus',
      excludeFoods: [' ', 'x'.repeat(61), ...Array.from({ length: 30 }, (_, i) => `f${i}`)],
      q: 'q'.repeat(300),
    })
    assert.equal(saved.sort, 'newest')
    assert.equal(saved.q.length, 200)
    assert.equal(saved.exclude_ingredients.length, 20)
    assert.equal(saved.exclude_ingredients[0], 'f0')
  })
})

describe('fromSmartFilter', () => {
  it('round-trips the controls', () => {
    assert.deepEqual(fromSmartFilter(toSmartFilter(FULL)), { ...FULL, q: 'pasta' })
    assert.deepEqual(fromSmartFilter(toSmartFilter(EMPTY_FILTER)), EMPTY_FILTER)
  })
})

describe('describeRules', () => {
  it('lists each rule, and the sort only when it is not the default', () => {
    assert.deepEqual(describeRules(toSmartFilter(FULL)).map((r) => r.key), [
      'q', 'tag', 'tag', 'excludeTag', 'excludeIngredient', 'favorites', 'minRating', 'kosher', 'source', 'creator', 'maxMinutes', 'sort',
    ])
    assert.deepEqual(describeRules(toSmartFilter(EMPTY_FILTER)), [])
  })
})
