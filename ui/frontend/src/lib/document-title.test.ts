import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { APP_NAME, claimDocumentTitle, documentTitle, setRouteTitle } from './document-title.ts'

describe('document title', () => {
  it('adds the app name in a browser and leaves it out in the app', () => {
    assert.equal(documentTitle('Library', false), `Library · ${APP_NAME}`)
    assert.equal(documentTitle('Library', true), 'Library')
    assert.equal(documentTitle('ספרייה', true), 'ספרייה')
  })

  it('falls back to the app name, never doubling it', () => {
    assert.equal(documentTitle('', false), APP_NAME)
    assert.equal(documentTitle('  ', true), APP_NAME)
    assert.equal(documentTitle(APP_NAME, false), APP_NAME)
  })

  it('lets a page claim the title over the route until it releases it', () => {
    const doc = { title: '' }
    setRouteTitle('Job progress', doc)
    assert.equal(doc.title, 'Job progress')
    const release = claimDocumentTitle('Shakshuka', doc)
    setRouteTitle('Job progress', doc)
    assert.equal(doc.title, 'Shakshuka')
    release()
    setRouteTitle('Library', doc)
    assert.equal(doc.title, 'Library')
  })
})
