import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, it } from 'node:test'

import en from '../locales/en.ts'
import he from '../locales/he.ts'
import { DEFAULT_LIST_NAME, listName } from './shopping-list-name.ts'

describe('listName', () => {
  it('translates only the server default name', () => {
    assert.equal(listName('Shopping list', he.shopping.title), 'רשימת קניות')
    assert.equal(listName('Shopping list', en.shopping.title), 'Shopping list')
    assert.equal(listName('Weekly', he.shopping.title), 'Weekly')
    assert.equal(listName('shopping list', he.shopping.title), 'shopping list')
  })

  it('matches the server constant', () => {
    const server = readFileSync(new URL('../../../../kitchen/shopping.py', import.meta.url), 'utf8')
    assert.ok(server.includes(`DEFAULT_LIST_NAME = "${DEFAULT_LIST_NAME}"`))
  })

  it('is used wherever the shopping page shows a list name', () => {
    const page = readFileSync(new URL('../pages/shopping-page.tsx', import.meta.url), 'utf8')
    assert.ok(!/`\$\{l\.name\}/.test(page), 'the list picker must show listName(l.name, …)')
    assert.ok(page.includes("listName(l.name, t('shopping.title'))"))
  })
})
