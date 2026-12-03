import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { isPageShortcut } from './page-keys.ts'

type FakeNode = { closest(selector: string): FakeNode | null }
const node = (role: string | null, parent: FakeNode | null = null): FakeNode => {
  const self: FakeNode = { closest: (sel) => (role && sel.includes(`[role="${role}"]`) ? self : (parent?.closest(sel) ?? null)) }
  return self
}
const key = (target: unknown, defaultPrevented = false) => ({ target: target as EventTarget | null, defaultPrevented })

describe('isPageShortcut', () => {
  it('acts on a key press that reached the page', () => {
    assert.equal(isPageShortcut(key(node(null, node('main')))), true)
    assert.equal(isPageShortcut(key(null)), true)
    assert.equal(isPageShortcut(key({})), true) // window or document: no closest()
  })

  it('leaves a key an open sheet or dialog already handled, such as Escape closing it', () => {
    assert.equal(isPageShortcut(key(node(null), true)), false)
  })

  it('leaves keys pressed inside a sheet, dialog or alert dialog', () => {
    assert.equal(isPageShortcut(key(node(null, node('dialog')))), false)
    assert.equal(isPageShortcut(key(node('checkbox', node('alertdialog')))), false)
  })
})
