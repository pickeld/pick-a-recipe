import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { announcementText, focusMovedSince, isNewScreen, needsAnnouncement, shouldTakeFocus } from './route-focus.ts'

const element = (tagName: string, extra: { isContentEditable?: boolean; inDialog?: boolean } = {}) => ({
  tagName,
  isContentEditable: extra.isContentEditable ?? false,
  closest: (selector: string) => (extra.inDialog && selector.includes('dialog') ? {} : null),
})

describe('isNewScreen', () => {
  it('leaves the first screen of a load alone in the browser', () => {
    assert.equal(isNewScreen(null, '/login'), false)
    assert.equal(isNewScreen(null, '/login', false), false)
  })

  it('takes the first screen of a document in the app, where nothing else announces it', () => {
    assert.equal(isNewScreen(null, '/settings', true), true)
  })

  it('treats later screens the same in the app and the browser', () => {
    for (const inApp of [false, true]) {
      assert.equal(isNewScreen('/library', '/library/7', inApp), true, String(inApp))
      assert.equal(isNewScreen('/library', '/library', inApp), false, String(inApp))
    }
  })

  it('is true for another pathname', () => {
    assert.equal(isNewScreen('/library', '/library/7'), true)
  })

  it('is false for the same pathname', () => {
    assert.equal(isNewScreen('/library', '/library'), false)
  })
})

describe('focusMovedSince', () => {
  const link = { id: 'link' }
  const field = { id: 'field' }

  it('is false while focus stays where the screen began, or falls back to the body', () => {
    assert.equal(focusMovedSince(null, null), false)
    assert.equal(focusMovedSince(link, link), false)
    assert.equal(focusMovedSince(link, null), false)
  })

  it('is true once something else took focus while the screen waited for its h1', () => {
    assert.equal(focusMovedSince(null, field), true)
    assert.equal(focusMovedSince(link, field), true)
  })
})

describe('shouldTakeFocus', () => {
  it('takes focus from the body or a link the old screen left behind', () => {
    assert.equal(shouldTakeFocus(null), true)
    assert.equal(shouldTakeFocus(element('BODY')), true)
    assert.equal(shouldTakeFocus(element('A')), true)
  })

  it('keeps an autofocused field', () => {
    for (const tag of ['INPUT', 'TEXTAREA', 'SELECT']) assert.equal(shouldTakeFocus(element(tag)), false, tag)
    assert.equal(shouldTakeFocus(element('DIV', { isContentEditable: true })), false)
  })

  it('keeps focus inside an open dialog', () => {
    assert.equal(shouldTakeFocus(element('BUTTON', { inDialog: true })), false)
  })
})

describe('needsAnnouncement', () => {
  it('skips a heading that already reads the title', () => {
    assert.equal(needsAnnouncement('Settings', ' Settings '), false)
  })

  it('announces when the focus target says something else or is not a heading', () => {
    assert.equal(needsAnnouncement('Library', 'Pasta al limone'), true)
    assert.equal(needsAnnouncement('Library', null), true)
  })

  it('never announces an empty title', () => {
    assert.equal(needsAnnouncement('', null), false)
  })

  it('in the app, skips any focused heading but still announces a screen without one', () => {
    assert.equal(needsAnnouncement('Library', 'Pasta al limone', true), false)
    assert.equal(needsAnnouncement('Library', null, true), true)
  })

  it('announces when the focused h1 is still empty', () => {
    assert.equal(needsAnnouncement('Library', '  ', true), true)
  })
})

describe('announcementText', () => {
  it('writes a new title as is', () => {
    assert.equal(announcementText('Library', 'Settings'), 'Settings')
  })

  it('changes a repeated title so the region speaks again', () => {
    const again = announcementText('Library', 'Library')
    assert.notEqual(again, 'Library')
    assert.equal(again.trim(), 'Library')
    assert.equal(announcementText(again, 'Library'), 'Library')
  })
})
