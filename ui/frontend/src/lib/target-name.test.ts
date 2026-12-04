import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, it } from 'node:test'

import en from '../locales/en.ts'
import he from '../locales/he.ts'
import { isolate, targetName } from './target-name.ts'

const source = (path: string) => readFileSync(new URL(`../../../../${path}`, import.meta.url), 'utf8')

const lookup = (messages: unknown, key: string) =>
  key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)

const translator = (messages: unknown) => (key: string) => {
  const text = lookup(messages, key)
  if (typeof text !== 'string') throw new Error(`missing ${key}`)
  return text
}

describe('targetName', () => {
  const t = translator(he)

  it('translates the stored labels and ids', () => {
    assert.equal(targetName('Library', t), 'ספריית המתכונים')
    assert.equal(targetName('library', t), 'ספריית המתכונים')
    assert.equal(targetName('tandoor', t), 'Tandoor')
    assert.equal(targetName('Mealie', t), 'Mealie')
    assert.equal(targetName('mealie', translator(en)), 'Mealie')
    assert.equal(targetName('Library', translator(en)), 'Library')
  })

  it('joins several targets in the UI language', () => {
    assert.equal(targetName('Library & Mealie', t), 'ספריית המתכונים ו־Mealie')
    assert.equal(targetName('Library & Tandoor & Mealie', translator(en)), 'Library & Tandoor & Mealie')
  })

  it('names the no-target and fallback values', () => {
    assert.equal(targetName('none', t), 'ללא יעד')
    assert.equal(targetName('no target', t), 'ללא יעד')
    assert.equal(targetName('recipe manager', t), 'מנהל המתכונים')
    assert.equal(targetName('', t), 'מנהל המתכונים')
    assert.equal(targetName(null, t), 'מנהל המתכונים')
    assert.equal(targetName(undefined, translator(en)), 'recipe manager')
  })

  it('shows an unknown value as stored', () => {
    assert.equal(targetName('Paprika', t), 'Paprika')
    assert.equal(targetName('Library & Paprika', t), 'ספריית המתכונים ו־Paprika')
  })

  it('knows every label in uploaders.TARGET_LABELS', () => {
    const labels = /TARGET_LABELS = \{([^}]*)\}/.exec(source('uploaders.py'))?.[1] ?? ''
    const pairs = [...labels.matchAll(/'(\w+)': '([^']+)'/g)].map((m) => [m[1], m[2]])
    assert.ok(pairs.length >= 3, 'could not read TARGET_LABELS')
    for (const [id, label] of pairs) {
      assert.equal(targetName(id, translator(en)), label, `${id} should read as ${label}`)
      assert.equal(targetName(label, translator(en)), label)
    }
  })

  it('wraps a name in a first-strong isolate', () => {
    assert.equal(isolate('Tandoor'), '\u2068Tandoor\u2069')
  })

  it('never glues the Hebrew prefix ל to a target slot, which may hold Hebrew or Latin', () => {
    const hebrew = source('ui/frontend/src/locales/he.ts')
    assert.ok(!/ל-\{\{targets?\}\}/.test(hebrew), 'he.ts attaches ל- to {{target}}')
  })

  it('is used wherever the web shows an output_target', () => {
    for (const path of ['ui/frontend/src/pages/tasks-page.tsx', 'ui/frontend/src/components/recipe-preview-host.tsx']) {
      const src = source(path)
      assert.ok(!/\{\s*[\w.?]*output_target\s*\}/.test(src), `${path} renders output_target raw`)
      assert.ok(!/\btarget: [\w.?]*(output_target|outputTarget)\b/.test(src), `${path} passes output_target raw`)
      assert.ok(src.includes('targetName('), `${path} should use targetName`)
    }
  })
})
