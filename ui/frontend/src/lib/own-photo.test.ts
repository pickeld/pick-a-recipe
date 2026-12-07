import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import en from '../locales/en.ts'
import he from '../locales/he.ts'
import { OWN_PHOTO_ERROR_KEYS, ownPhotoErrorKey } from './own-photo.ts'

const lookup = (messages: unknown, key: string) =>
  key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)

class FakeApiError extends Error {
  code?: string
  constructor(message: string, code?: string) {
    super(message)
    this.code = code
  }
}

describe('ownPhotoErrorKey', () => {
  it('maps each server code to its own message', () => {
    assert.equal(ownPhotoErrorKey(new FakeApiError('This recipe cannot take more photos', 'too_many_photos')), 'tasks.ownPhotoTooMany')
    assert.equal(ownPhotoErrorKey(new FakeApiError('x', 'upload_not_pending')), 'tasks.ownPhotoNotPending')
    assert.equal(ownPhotoErrorKey(new FakeApiError('x', 'no_image')), 'tasks.ownPhotoMissing')
    assert.equal(ownPhotoErrorKey(new FakeApiError('Unsupported image type', 'invalid_image')), 'tasks.ownPhotoInvalid')
  })

  it('falls back to the generic message, never the server text', () => {
    assert.equal(ownPhotoErrorKey(new TypeError('Failed to fetch')), 'tasks.ownPhotoFailed')
    assert.equal(ownPhotoErrorKey(new FakeApiError('Internal error', 'busy')), 'tasks.ownPhotoFailed')
    assert.equal(ownPhotoErrorKey(new FakeApiError('Internal error', 'toString')), 'tasks.ownPhotoFailed')
    assert.equal(ownPhotoErrorKey(undefined), 'tasks.ownPhotoFailed')
    assert.equal(ownPhotoErrorKey(null), 'tasks.ownPhotoFailed')
  })

  it('has every message in English and Hebrew', () => {
    for (const key of [...Object.values(OWN_PHOTO_ERROR_KEYS), 'tasks.ownPhotoFailed']) {
      assert.equal(typeof lookup(en, key), 'string', `en ${key}`)
      assert.equal(typeof lookup(he, key), 'string', `he ${key}`)
      assert.notEqual(lookup(he, key), lookup(en, key), `he ${key} is translated`)
    }
  })
})
