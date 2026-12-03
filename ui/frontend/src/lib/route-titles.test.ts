import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, it } from 'node:test'
import { parse } from 'yaml'

import en from '../locales/en.ts'
import he from '../locales/he.ts'
import { FALLBACK_TITLE, ROUTE_TITLES, titleKey } from './route-titles.ts'

type Rule = { pattern: string; title_key: string | null }

const parity = parse(readFileSync(new URL('../../../../contracts/parity.yaml', import.meta.url), 'utf8')) as { rules: Rule[] }
const lookup = (messages: unknown, key: string) =>
  key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)

describe('route titles', () => {
  it('match the title_key of every titled parity.yaml rule', () => {
    const titled = Object.fromEntries(parity.rules.filter((r) => r.title_key !== null).map((r) => [r.pattern, r.title_key]))
    assert.deepEqual(ROUTE_TITLES, titled)
  })

  it('name keys that exist in both locales', () => {
    for (const key of [...Object.values(ROUTE_TITLES), FALLBACK_TITLE]) {
      assert.equal(typeof lookup(en, key), 'string', `en is missing ${key}`)
      assert.equal(typeof lookup(he, key), 'string', `he is missing ${key}`)
    }
  })

  it('resolve concrete paths, keeping cook mode apart from recipe detail', () => {
    const cases: Array<[string, string]> = [
      ['/', 'nav.extraction'],
      ['/library', 'nav.library'],
      ['/library/', 'nav.library'],
      ['/library/1', 'nav.library'],
      ['/library/1/cook', 'cook.title'],
      ['/library/1/edit', 'editor.editTitle'],
      ['/library/1/plan', 'plan.addTitle'],
      ['/jobs/x', 'nav.jobProgress'],
      ['/s/abc', 'share.sharedWithYou'],
      ['/cook-log', 'nav.cookLog'],
      ['/login', FALLBACK_TITLE],
      ['/jobs/', FALLBACK_TITLE],
      ['/library/1/cook/extra', FALLBACK_TITLE],
      ['/nope', FALLBACK_TITLE],
    ]
    for (const [path, key] of cases) assert.equal(titleKey(path), key, path)
  })
})
