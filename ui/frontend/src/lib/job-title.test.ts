import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import en from '../locales/en.ts'
import he from '../locales/he.ts'
import { isUploadSource, jobSource, jobTitle } from './job-title.ts'

const t = (key: string) => `<${key}>`
const UPLOAD = 'upload:0123456789abcdef0123456789abcdef'

describe('jobTitle', () => {
  it('names a queued upload "Uploaded video", never its raw source', () => {
    assert.equal(jobTitle({ url: UPLOAD, video_title: null }, t), '<job.uploadedVideo>')
    assert.equal(jobTitle({ url: UPLOAD, video_title: '  ' }, t), '<job.uploadedVideo>')
    assert.equal(jobTitle({ url: UPLOAD, video_title: UPLOAD }, t), '<job.uploadedVideo>')
  })

  it("translates the server's English fallback title for an upload", () => {
    assert.equal(jobTitle({ url: UPLOAD, video_title: 'Uploaded video' }, t), '<job.uploadedVideo>')
  })

  it('keeps the title or file name an upload carries, and the recipe name first', () => {
    assert.equal(jobTitle({ url: UPLOAD, video_title: 'pasta.mp4' }, t), 'pasta.mp4')
    assert.equal(jobTitle({ url: UPLOAD, video_title: 'pasta.mp4', recipe_name: 'Pasta' }, t), 'Pasta')
  })

  it('leaves a link without a title to the caller', () => {
    assert.equal(jobTitle({ url: 'https://youtu.be/x', video_title: null }, t), null)
    assert.equal(jobTitle({ url: 'https://youtu.be/x', video_title: 'Soup' }, t), 'Soup')
    assert.equal(jobTitle({ url: 'https://youtu.be/x', video_title: 'Uploaded video' }, t), 'Uploaded video')
  })

  it('has the label in both languages', () => {
    assert.equal(en.job.uploadedVideo, 'Uploaded video')
    assert.ok(he.job.uploadedVideo && he.job.uploadedVideo !== en.job.uploadedVideo)
  })
})

describe('jobSource', () => {
  it('hides the source of an upload and keeps a link', () => {
    assert.equal(jobSource(UPLOAD), '')
    assert.equal(jobSource('https://youtu.be/x'), 'https://youtu.be/x')
    assert.equal(jobSource(null), '')
    assert.equal(isUploadSource('https://upload:x'), false)
  })
})
