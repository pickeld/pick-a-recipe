import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import en from '../locales/en.ts'
import he from '../locales/he.ts'
import { ApiError } from './api.ts'
import { reuploadErrorMessage, reuploadTargets } from './reupload-targets.ts'

const lookup = (messages: unknown, key: string) =>
  key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)

const translator = (messages: unknown) => (key: string, options?: Record<string, string>) => {
  const text = lookup(messages, key)
  if (typeof text !== 'string') throw new Error(`missing ${key}`)
  return text.replace(/\{\{(\w+)\}\}/g, (_, name: string) => options?.[name] ?? '')
}

describe('reuploadTargets', () => {
  it('offers only the external targets the server reports as configured', () => {
    assert.deepEqual(reuploadTargets({ upload_targets: ['library', 'mealie'] }), ['mealie'])
    assert.deepEqual(reuploadTargets({ upload_targets: ['library', 'mealie', 'tandoor'] }), ['tandoor', 'mealie'])
    assert.deepEqual(reuploadTargets({ upload_targets: ['library'] }), [])
  })

  it('offers nothing before the session loads, and both to an older server without the list', () => {
    assert.deepEqual(reuploadTargets(undefined), [])
    assert.deepEqual(reuploadTargets(null), [])
    assert.deepEqual(reuploadTargets({}), ['tandoor', 'mealie'])
  })
})

describe('reuploadErrorMessage', () => {
  const raw = "Invalid URL '/api/recipes': No scheme supplied."

  it('maps target_not_configured to localized text naming the target, in both languages', () => {
    const err = new ApiError(400, raw, 'target_not_configured')
    for (const messages of [en, he]) {
      const text = reuploadErrorMessage(err, 'mealie', translator(messages))
      assert.ok(text.includes('Mealie'), text)
      assert.ok(!text.includes('Invalid URL'), text)
    }
    assert.notEqual(reuploadErrorMessage(err, 'mealie', translator(en)), reuploadErrorMessage(err, 'mealie', translator(he)))
  })

  it('keeps the server message for other errors and falls back when there is none', () => {
    const t = translator(en)
    assert.equal(reuploadErrorMessage(new ApiError(500, 'Mealie said no'), 'mealie', t), 'Mealie said no')
    assert.equal(reuploadErrorMessage('boom', 'mealie', t), t('tasks.reuploadFailed'))
  })
})
