import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import type { Ingredient, Recipe, Step } from './kitchen.ts'
import { applyTranslation, type RecipeTranslation } from './translation.ts'

const ing = (food: string, amount: number): Ingredient => ({
  id: 1, position: 0, section: 'Sauce', food, quantity: String(amount), unit: 'g', notes: 'crushed', raw: '',
  optional: false, scalable: true, amount, amount_max: null, display_quantity: String(amount), display_unit: 'g',
})
const step = (text: string): Step => ({ position: 0, section: '', text, timers: [{ seconds: 600, max_seconds: null, label: '10 min' }], ingredient_refs: [0] })
const recipe = {
  name: 'Shakshuka', description: 'Eggs in sauce',
  ingredients: [ing('tomatoes', 800), ing('eggs', 4)],
  steps: [step('Simmer 10 minutes.'), step('Add the eggs.')],
} as Pick<Recipe, 'name' | 'description' | 'ingredients' | 'steps'>

const tr: RecipeTranslation = {
  lang: 'he', dir: 'rtl', stale: false, updated_at: '',
  name: 'שקשוקה', description: '',
  ingredients: [{ food: 'עגבניות', notes: 'מרוסקות', section: 'רוטב' }],
  steps: [{ text: 'לבשל 10 דקות.', section: '' }, { text: '', section: '' }],
}

describe('applyTranslation', () => {
  it('replaces words and keeps amounts, units, timers and links', () => {
    const shown = applyTranslation(recipe, tr)
    assert.equal(shown.name, 'שקשוקה')
    assert.equal(shown.description, '')
    assert.deepEqual(
      [shown.ingredients[0].food, shown.ingredients[0].notes, shown.ingredients[0].section, shown.ingredients[0].amount, shown.ingredients[0].unit],
      ['עגבניות', 'מרוסקות', 'רוטב', 800, 'g'],
    )
    assert.deepEqual(shown.steps[0].timers, recipe.steps[0].timers)
    assert.deepEqual(shown.steps[0].ingredient_refs, [0])
  })

  it('falls back to the original where the translation has nothing', () => {
    const shown = applyTranslation(recipe, tr)
    assert.equal(shown.ingredients[1].food, 'eggs')
    assert.equal(shown.steps[1].text, 'Add the eggs.')
    assert.equal(recipe.ingredients[0].food, 'tomatoes')
  })
})
