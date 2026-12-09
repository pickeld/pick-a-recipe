import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { clampGuests, groupByCourse, localized } from './events.ts'
import type { Course, EventDish } from './kitchen.ts'

const dish = (id: number, course: Course | null, position = id): EventDish => ({
  id, recipe_id: `r${id}`, course, position, name: `Dish ${id}`, image_url: null, base_servings: 4, servings: 8,
  scaled: true, ingredients: [],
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
