import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import en from '../locales/en.ts'
import he from '../locales/he.ts'
import { RECIPE_EXPORTS, recipeExportUrl } from './recipe-exports.ts'

const label = (locale: typeof en, key: string) => key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown>)?.[part], locale)

describe('recipe exports', () => {
  it('offers JSON, then Cooklang', () => {
    assert.deepEqual(RECIPE_EXPORTS.map((e) => e.format), ['json', 'cooklang'])
  })

  it('points each format at its endpoint, with the id encoded', () => {
    assert.equal(recipeExportUrl('abc'), '/api/kitchen/recipes/abc/export')
    assert.equal(recipeExportUrl('abc', 'json'), '/api/kitchen/recipes/abc/export')
    assert.equal(recipeExportUrl('abc', 'cooklang'), '/api/kitchen/recipes/abc/export.cook')
    assert.equal(recipeExportUrl('a/b c', 'cooklang'), '/api/kitchen/recipes/a%2Fb%20c/export.cook')
  })

  it('has a label in English and Hebrew', () => {
    for (const { labelKey } of RECIPE_EXPORTS) {
      assert.equal(typeof label(en, labelKey), 'string', `en ${labelKey}`)
      assert.equal(typeof label(he, labelKey), 'string', `he ${labelKey}`)
      assert.notEqual(label(he, labelKey), label(en, labelKey), `he ${labelKey} is translated`)
    }
    assert.equal(label(en, 'recipe.exportCooklang'), 'Export as Cooklang (.cook)')
  })
})
