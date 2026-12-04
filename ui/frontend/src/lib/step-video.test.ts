import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { clockTime, stepVideoUrl, youtubeVideoId } from './step-video.ts'

const ID = 'dQw4w9WgXcQ'

describe('youtubeVideoId', () => {
  it('reads watch, youtu.be and Shorts links', () => {
    for (const url of [
      `https://www.youtube.com/watch?v=${ID}`,
      `https://youtube.com/watch?feature=share&v=${ID}&t=40`,
      `https://m.youtube.com/watch?v=${ID}`,
      `http://www.youtube.com/watch/?v=${ID}`,
      `https://youtu.be/${ID}`,
      `https://youtu.be/${ID}/?si=abc`,
      `https://www.youtube.com/shorts/${ID}`,
      `https://youtube.com/shorts/${ID}/?feature=share`,
      `https://WWW.YouTube.com/watch?v=${ID}`,
    ]) assert.equal(youtubeVideoId(url), ID, url)
  })

  it('refuses other sites, schemes and malformed ids', () => {
    for (const url of [
      '',
      'not a url',
      `javascript:alert(1)//https://youtu.be/${ID}`,
      `data:text/html,https://youtu.be/${ID}`,
      `ftp://youtu.be/${ID}`,
      `https://evil.example/watch?v=${ID}`,
      `https://youtube.com.evil.example/watch?v=${ID}`,
      `https://notyoutube.com/watch?v=${ID}`,
      `https://user:pass@www.youtube.com/watch?v=${ID}`,
      `https://www.youtube.com/watch?v=${ID}x`,
      'https://www.youtube.com/watch?v=short',
      `https://www.youtube.com/watch?v=${ID.slice(0, 10)}"`,
      'https://www.youtube.com/watch?v=%22onmouseover%3D',
      `https://www.youtube.com/embed/${ID}`,
      `https://www.youtube.com/shorts/${ID}/extra`,
      `https://youtu.be/${ID}/extra`,
      `https://www.tiktok.com/@cook/video/123`,
      `https://www.instagram.com/reel/abc/`,
      '/api/kitchen/uploads/video.mp4',
    ]) assert.equal(youtubeVideoId(url), null, url)
  })
})

describe('stepVideoUrl', () => {
  it('builds the canonical watch URL at the start second', () => {
    assert.equal(stepVideoUrl(`https://youtu.be/${ID}?t=99`, 65), `https://www.youtube.com/watch?v=${ID}&t=65s`)
    assert.equal(stepVideoUrl(`https://www.youtube.com/shorts/${ID}`, 0), `https://www.youtube.com/watch?v=${ID}&t=0s`)
  })

  it('needs a whole, non-negative start and a YouTube source', () => {
    const src = `https://www.youtube.com/watch?v=${ID}`
    for (const start of [null, undefined, -1, 1.5, Number.NaN, Infinity, '12', true]) {
      assert.equal(stepVideoUrl(src, start), null, String(start))
    }
    assert.equal(stepVideoUrl('', 5), null)
    assert.equal(stepVideoUrl(null, 5), null)
    assert.equal(stepVideoUrl('https://www.tiktok.com/@a/video/1', 5), null)
  })
})

describe('clockTime', () => {
  it('formats minutes and hours', () => {
    assert.equal(clockTime(0), '0:00')
    assert.equal(clockTime(65), '1:05')
    assert.equal(clockTime(3725), '1:02:05')
  })
})
