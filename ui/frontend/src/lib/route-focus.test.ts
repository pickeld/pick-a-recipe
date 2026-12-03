import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { announcementText, isNewScreen, needsAnnouncement, shouldTakeFocus } from './route-focus.ts'

const element = (tagName: string, extra: { isContentEditable?: boolean; inDialog?: boolean } = {}) => ({
  tagName,
  isContentEditable: extra.isContentEditable ?? false,
  closest: (selector: string) => (extra.inDialog && selector.includes('dialog') ? {} : null),
})

describe('isNewScreen', () => {
  it('leaves the first screen of a load alone', () => {
    assert.equal(isNewScreen(null, '/login'), false)
  })

  it('is true for another pathname', () => {
    assert.equal(isNewScreen('/library', '/library/7'), true)
  })

  it('is false for the same pathname', () => {
    assert.equal(isNewScreen('/library', '/library'), false)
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
