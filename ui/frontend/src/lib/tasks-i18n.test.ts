import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, it } from 'node:test'

import en from '../locales/en.ts'
import he from '../locales/he.ts'

type Tree = { [key: string]: string | Tree }

const lookup = (messages: unknown, key: string) =>
  key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)

/** Dotted paths of every string leaf under `tree`. */
function leaves(tree: Tree, prefix = ''): string[] {
  return Object.entries(tree).flatMap(([k, v]) =>
    typeof v === 'string' ? [prefix + k] : leaves(v, `${prefix}${k}.`),
  )
}

/** True when `key` is a string in `messages`, directly or as i18next plural forms. */
function hasKey(messages: unknown, key: string, forms: string[]): boolean {
  if (typeof lookup(messages, key) === 'string') return true
  return forms.every((f) => typeof lookup(messages, `${key}_${f}`) === 'string')
}

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
const page = read('../pages/tasks-page.tsx')
/** Components the Tasks page renders that hold their own strings. */
const parts = [
  '../components/image-picker.tsx',
  '../components/recipe-edit-form.tsx',
  '../components/recipe-view.tsx',
  '../components/recipe-preview-host.tsx',
]
const keyPattern = /'((?:tasks|job|common|nav|editor|recipe|nutrition|time)\.[\w.]+)'/g

describe('tasks page strings', () => {
  it('has every en tasks.* key in he, with all Hebrew plural forms', () => {
    for (const key of leaves(en.tasks as Tree, 'tasks.')) {
      const plural = key.match(/^(.*)_(one|other)$/)
      if (plural) {
        assert.ok(hasKey(he, plural[1], ['one', 'two', 'other']), `he is missing plural forms of ${plural[1]}`)
      } else {
        assert.equal(typeof lookup(he, key), 'string', `he is missing ${key}`)
      }
    }
  })

  it('names two items the same way in the bulk delete title and its button', () => {
    const tasks = he.tasks as unknown as Record<string, string>
    assert.match(tasks.bulkDeleteTitle_two, /שני הפריטים/)
    assert.match(tasks.deleteSelected_two, /שני הפריטים/)
  })

  it('only references keys that exist in both locales', () => {
    const keys = new Set([page, ...parts.map(read)].flatMap((src) => [...src.matchAll(keyPattern)].map((m) => m[1])))
    assert.ok(keys.size > 20, 'expected the page to reference its strings by key')
    for (const key of keys) {
      assert.ok(hasKey(en, key, ['one', 'other']), `en is missing ${key}`)
      assert.ok(hasKey(he, key, ['one', 'two', 'other']), `he is missing ${key}`)
    }
  })

  it('leaves no hard-coded English in the recipe components', () => {
    for (const path of parts) {
      const src = read(path)
      for (const word of ['Ingredients', 'Instructions', 'Nutrition', 'Calories', 'Dish candidate', 'AI pick', 'Select the best photo', 'Add section', 'Yield', 'Recipe Preview', 'Review before', 'Confirm Upload', 'Upload confirmed', 'Upload cancelled', 'is waiting for']) {
        assert.ok(!new RegExp("[>'\"`(=]\\s*" + word).test(src), `${path} still has "${word}"`)
      }
    }
  })

  it('has every nutrition chip label in both locales', () => {
    for (const key of ['calories', 'proteinContent', 'fatContent', 'carbohydrateContent', 'fiberContent', 'sugarContent', 'sodiumContent']) {
      assert.equal(typeof lookup(en, `nutrition.keys.${key}`), 'string')
      assert.equal(typeof lookup(he, `nutrition.keys.${key}`), 'string')
    }
  })

  it('has a bulk result message for every bulk action', () => {
    for (const action of ['approve', 'reject', 'cancel']) {
      assert.equal(typeof lookup(en, `tasks.bulkResult.${action}`), 'string')
      assert.equal(typeof lookup(he, `tasks.bulkResult.${action}`), 'string')
    }
  })

  it('counts the items in the bulk delete button', () => {
    assert.ok(page.includes("t('tasks.deleteSelected', { count: selected.size })"))
    assert.equal(lookup(en, 'tasks.deleteSelected_one'), 'Delete')
    assert.equal(lookup(en, 'tasks.deleteSelected_other'), 'Delete {{count}}')
    assert.equal(lookup(he, 'tasks.deleteSelected_one'), 'מחיקה')
    assert.equal(lookup(en, 'tasks.deleteAll'), undefined)
  })

  it('points the target arrow along the reading direction', () => {
    assert.equal(lookup(en, 'tasks.rowTarget'), '→ {{target}}')
    assert.equal(lookup(he, 'tasks.rowTarget'), '← {{target}}')
    // Isolated, the name stays next to the arrow when a Latin URL host follows it in the Hebrew row meta.
    assert.ok(page.includes("t('tasks.rowTarget', { target: isolate(targetName(row.outputTarget, t)) })"))
  })

  it('labels the photo picker buttons and the toaster in both locales', () => {
    const picker = read('../components/image-picker.tsx')
    assert.ok(picker.includes('aria-pressed={img.index === value}'))
    assert.ok(!/\(<StarIcon/.test(picker), 'the AI-pick legend must not wrap the star in brackets')
    const toaster = read('../components/ui/sonner.tsx')
    for (const key of ['common.notifications', 'common.closeNotification']) {
      assert.ok(toaster.includes(`t("${key}")`), `sonner.tsx should use ${key}`)
      assert.equal(typeof lookup(en, key), 'string')
      assert.equal(typeof lookup(he, key), 'string')
    }
  })
})
