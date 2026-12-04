import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { basedOnLink } from './based-on.ts'

describe('based-on link', () => {
  it('names the page, and shows the URL without its query and fragment', () => {
    assert.deepEqual(basedOnLink({ url: 'https://chef.example/recipes/smash?utm_source=yt#print', name: '  Smash\n burgers ' }), {
      href: 'https://chef.example/recipes/smash?utm_source=yt#print',
      label: 'Smash burgers',
      shown: 'https://chef.example/recipes/smash',
    })
  })

  it('falls back to the host when the page has no name', () => {
    assert.equal(basedOnLink({ url: 'http://www.Chef.example/r', name: '' })?.label, 'chef.example')
    assert.equal(basedOnLink({ url: 'https://chef.example/r', name: '   ' })?.label, 'chef.example')
  })

  it('caps the name', () => {
    assert.equal(basedOnLink({ url: 'https://chef.example/r', name: 'x'.repeat(500) })?.label.length, 200)
  })

  it('refuses anything but a plain http(s) URL', () => {
    for (const url of ['javascript:alert(1)', 'data:text/html,x', 'ftp://chef.example/r', '/library/x', 'chef.example', 'https://u:p@chef.example/r', '']) {
      assert.equal(basedOnLink({ url, name: 'Smash' }), null, url)
    }
    assert.equal(basedOnLink(null), null)
    assert.equal(basedOnLink(undefined), null)
    assert.equal(basedOnLink({ url: 42 as unknown as string, name: 'x' }), null)
  })
})
