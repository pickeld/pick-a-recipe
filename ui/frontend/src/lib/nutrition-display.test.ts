import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import type { Nutrition } from './kitchen.ts'
import { countedShare, displayCalories, nutritionDisplay, nutritionLevelForShare, nutritionShare } from './nutrition-display.ts'

const base: Nutrition = {
  per_serving: { calories: 7 }, total: { calories: 28 }, matched: 1, usable: 4, source: 'auto',
  coverage: null, servings: 4,
  breakdown: [
    { index: 0, food: 'vanilla', matched: true, grams: 5, kcal: 28 },
    { index: 1, food: 'flour', matched: false, grams: null, kcal: null },
  ],
}

describe('nutritionLevelForShare', () => {
  it('uses the owner thresholds', () => {
    assert.equal(nutritionLevelForShare(0.8), 'full')
    assert.equal(nutritionLevelForShare(0.79), 'incomplete')
    assert.equal(nutritionLevelForShare(0.4), 'incomplete')
    assert.equal(nutritionLevelForShare(0.39), 'insufficient')
    assert.equal(nutritionLevelForShare(null), 'full')
  })
})

describe('nutritionShare', () => {
  it('prefers coverage and falls back to matched/usable', () => {
    assert.equal(nutritionShare({ coverage: 0.9, matched: 1, usable: 4 }), 0.9)
    assert.equal(nutritionShare({ coverage: null, matched: 1, usable: 4 }), 0.25)
    assert.equal(nutritionShare({ coverage: undefined, matched: 0, usable: 0 }), 0)
  })
})

describe('nutritionDisplay', () => {
  it('hides the 1-of-4 recipe with no coverage figure', () => {
    const d = nutritionDisplay(base)!
    assert.equal(d.level, 'insufficient')
    assert.equal(d.showPerServing, false)
    assert.equal(d.showTotal, false)
    assert.deepEqual(d.uncounted, ['flour'])
  })
  it('labels an incomplete estimate', () => {
    const d = nutritionDisplay({ ...base, coverage: 0.6 })!
    assert.equal(d.level, 'incomplete')
    assert.equal(d.showPerServing, true)
    assert.deepEqual(d.uncounted, ['flour'])
  })
  it('shows a full estimate plainly', () => {
    const d = nutritionDisplay({ ...base, coverage: 0.95 })!
    assert.equal(d.level, 'full')
    assert.deepEqual(d.uncounted, [])
  })
  it('drops per-serving when servings are unknown', () => {
    const d = nutritionDisplay({ ...base, coverage: 0.95, servings: null, per_serving: {} })!
    assert.equal(d.servingsMissing, true)
    assert.equal(d.showPerServing, false)
    assert.equal(d.showTotal, true)
  })
  it('always shows manual values', () => {
    const d = nutritionDisplay({ ...base, source: 'manual', matched: 0, usable: 0 })!
    assert.equal(d.level, 'full')
    assert.equal(d.showPerServing, true)
    assert.equal(d.servingsMissing, false)
  })
  it('is null without nutrition', () => {
    assert.equal(nutritionDisplay(null), null)
  })
})

describe('displayCalories', () => {
  it('hides calories below the minimum share only', () => {
    assert.equal(displayCalories(300, 0.3), null)
    assert.equal(displayCalories(300, 0.5), 300)
    assert.equal(displayCalories(300, null), 300)
    assert.equal(displayCalories(null, 0.9), null)
  })
})

describe('countedShare', () => {
  it('shows weighed coverage with one decimal and never rounds up across a threshold', () => {
    assert.deepEqual(countedShare({ ...base, coverage: 0.399 }), { kind: 'percent', pct: 39.9 })
    assert.deepEqual(countedShare({ ...base, coverage: 0.7996 }), { kind: 'percent', pct: 79.9 })
    assert.deepEqual(countedShare({ ...base, coverage: 0.6 }), { kind: 'percent', pct: 60 })
    assert.deepEqual(countedShare({ ...base, coverage: 0.8 }), { kind: 'percent', pct: 80 })
  })
  it('counts lines for legacy rows without coverage, and says nothing for hand-entered values', () => {
    assert.deepEqual(countedShare({ ...base, coverage: null }), { kind: 'lines', matched: 1, usable: 4 })
    assert.equal(countedShare({ ...base, source: 'manual' }), null)
  })
})

it('a payload without a servings key keeps per-serving values', () => {
  const n = { per_serving: { calories: 412 }, total: { calories: 1648 }, matched: 1, usable: 1, source: 'auto', breakdown: [] }
  const shown = nutritionDisplay(n as unknown as Nutrition)
  assert.equal(shown?.showPerServing, true)
  assert.equal(shown?.servingsMissing, false)
})
