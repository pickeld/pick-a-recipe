import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { clampGuests, conflictingDishes, groupByCourse, kosherNotices, localized } from './events.ts'
import type { Course, EventDish, KosherCheck } from './kitchen.ts'

const dish = (id: number, course: Course | null, position = id): EventDish => ({
  id, recipe_id: `r${id}`, course, position, name: `Dish ${id}`, image_url: null, base_servings: 4, servings: 8,
  scaled: true, kosher: { value: 'parve', source: 'suggested', suggested: 'parve' }, ingredients: [],
})

const check = (over: Partial<KosherCheck> = {}): KosherCheck => ({
  conflict: false, suggested: true, expect: null, against_expect: [],
  meat: [], dairy: [], parve: [], mixed: [], unknown: [], ...over,
})

describe('clampGuests', () => {
  it('keeps the count between 1 and 200, in whole guests', () => {
    assert.equal(clampGuests(0), 1)
    assert.equal(clampGuests(-4), 1)
    assert.equal(clampGuests(201), 200)
    assert.equal(clampGuests(7.6), 8)
    assert.equal(clampGuests(Number.NaN), 1)
    assert.equal(clampGuests(12), 12)
  })
})

describe('localized', () => {
  it('picks Hebrew for he, English otherwise', () => {
    const text = { en: 'Pesach seder', he: 'ליל הסדר' }
    assert.equal(localized(text, 'he'), 'ליל הסדר')
    assert.equal(localized(text, 'he-IL'), 'ליל הסדר')
    assert.equal(localized(text, 'en'), 'Pesach seder')
    assert.equal(localized(null, 'he'), '')
  })
})

describe('groupByCourse', () => {
  it('keeps every preset slot, empty ones too, in the preset order', () => {
    const groups = groupByCourse(['starter', 'main', 'dessert'], [dish(1, 'main'), dish(2, 'starter')])
    assert.deepEqual(groups.map((g) => [g.course, g.dishes.map((d) => d.id)]), [
      ['starter', [2]], ['main', [1]], ['dessert', []],
    ])
  })

  it('adds courses only dishes name, then dishes without a course', () => {
    const groups = groupByCourse(['main'], [dish(1, null), dish(2, 'soup'), dish(3, 'main'), dish(4, 'starter')])
    assert.deepEqual(groups.map((g) => g.course), ['main', 'starter', 'soup', null])
    assert.deepEqual(groups.at(-1)?.dishes.map((d) => d.id), [1])
  })

  it('orders dishes by position within a course', () => {
    const groups = groupByCourse(['side'], [dish(1, 'side', 5), dish(2, 'side', 1)])
    assert.deepEqual(groups[0].dishes.map((d) => d.id), [2, 1])
  })

  it('has no groups for a blank event without dishes', () => {
    assert.deepEqual(groupByCourse([], []), [])
  })
})

describe('kosherNotices', () => {
  it('warns on a conflict first, then the custom, then unknown dishes', () => {
    assert.deepEqual(kosherNotices(check({ conflict: true, meat: [1], dairy: [2], unknown: [3], against_expect: [1] })), [
      { kind: 'conflict' }, { kind: 'againstExpect', count: 1 }, { kind: 'unknown', count: 1 },
    ])
  })

  it('names unknown dishes without calling the menu a conflict', () => {
    assert.deepEqual(kosherNotices(check({ meat: [1], unknown: [2, 3] })), [{ kind: 'unknown', count: 2 }])
  })

  it('is quiet for a clean or missing check', () => {
    assert.deepEqual(kosherNotices(check({ meat: [1], parve: [2] })), [])
    assert.deepEqual(kosherNotices(undefined), [])
  })
})

describe('conflictingDishes', () => {
  it('marks meat and dairy dishes, and mixed ones', () => {
    assert.deepEqual([...conflictingDishes(check({ conflict: true, meat: [1], dairy: [2], parve: [3], unknown: [4] }))].sort(), [1, 2])
    assert.deepEqual([...conflictingDishes(check({ conflict: true, mixed: [5], meat: [1] }))], [5])
  })

  it('marks nothing without a conflict', () => {
    assert.equal(conflictingDishes(check({ meat: [1], unknown: [2] })).size, 0)
  })
})
