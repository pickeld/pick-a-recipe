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

const page = readFileSync(new URL('../pages/tasks-page.tsx', import.meta.url), 'utf8')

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

  it('only references keys that exist in both locales', () => {
    const keys = new Set([...page.matchAll(/'((?:tasks|job|common|nav)\.[\w.]+)'/g)].map((m) => m[1]))
    assert.ok(keys.size > 20, 'expected the page to reference its strings by key')
    for (const key of keys) {
      assert.ok(hasKey(en, key, ['one', 'other']), `en is missing ${key}`)
      assert.ok(hasKey(he, key, ['one', 'two', 'other']), `he is missing ${key}`)
    }
  })

  it('has a bulk result message for every bulk action', () => {
    for (const action of ['approve', 'reject', 'cancel']) {
      assert.equal(typeof lookup(en, `tasks.bulkResult.${action}`), 'string')
      assert.equal(typeof lookup(he, `tasks.bulkResult.${action}`), 'string')
    }
  })
})
