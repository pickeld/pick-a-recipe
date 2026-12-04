import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  DEFAULT_MAX_UPLOAD_BYTES, UploadError, errorFromResponse, newIdempotencyKey, parseRetryAfter, sendVideo, uploadErrorKey,
} from './video-upload.ts'

/** Just enough XMLHttpRequest for sendVideo: records the request, answers when told. */
class FakeXhr {
  method = ''
  url = ''
  withCredentials = false
  headers: Record<string, string> = {}
  body: FormData | null = null
  status = 0
  responseText = ''
  responseHeaders: Record<string, string> = {}
  aborted = false
  upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = { onprogress: null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  ontimeout: (() => void) | null = null
  onabort: (() => void) | null = null

  open(method: string, url: string) { this.method = method; this.url = url }
  setRequestHeader(name: string, value: string) { this.headers[name] = value }
  getResponseHeader(name: string) { return this.responseHeaders[name] ?? null }
  send(body: FormData) { this.body = body }
  abort() { this.aborted = true; this.onabort?.() }
  answer(status: number, body: unknown, headers: Record<string, string> = {}) {
    this.status = status
    this.responseText = typeof body === 'string' ? body : JSON.stringify(body)
    this.responseHeaders = headers
    this.onload?.()
  }
}

function start(extra: Partial<Parameters<typeof sendVideo>[0]> = {}) {
  const xhr = new FakeXhr()
  const progress: number[] = []
  const result = sendVideo({
    file: new Blob(['video bytes'], { type: 'video/mp4' }), fileName: 'IMG_1.MOV', idempotencyKey: 'upload-key-1',
    onProgress: (f) => progress.push(f), createRequest: () => xhr as unknown as XMLHttpRequest, ...extra,
  })
  return { xhr, progress, result }
}

describe('video upload', () => {
  it('assumes the server default until the server says otherwise', () => {
    assert.equal(DEFAULT_MAX_UPLOAD_BYTES, 99614720) // contracts/fixtures/job-upload.v1.json limits.max_bytes
  })

  it('makes keys in the server alphabet, new each time', () => {
    const a = newIdempotencyKey()
    assert.match(a, /^[A-Za-z0-9_-]{8,128}$/)
    assert.notEqual(a, newIdempotencyKey())
    assert.equal(newIdempotencyKey((b) => { b.fill(255) }), 'upload-' + 'ff'.repeat(16))
  })

  it('reads Retry-After as seconds or a date, within bounds', () => {
    assert.equal(parseRetryAfter('30'), 30)
    assert.equal(parseRetryAfter('0'), 1)
    assert.equal(parseRetryAfter('999999'), 900)
    assert.equal(parseRetryAfter(new Date(10_000 + 45_000).toUTCString(), 10_000), 45)
    assert.equal(parseRetryAfter(null), null)
    assert.equal(parseRetryAfter('soon'), null)
  })

  it('maps the fixture codes, keeping Retry-After only for 409, 429 and 503', () => {
    const busy = errorFromResponse(409, JSON.stringify({ error: 'Still running', code: 'busy' }), '5')
    assert.deepEqual([busy.status, busy.code, busy.retryAfter, busy.message], [409, 'busy', 5, 'Still running'])
    assert.equal(uploadErrorKey(busy), 'busy')
    assert.equal(errorFromResponse(429, '{"code":"too_many_uploads"}', '60').retryAfter, 60)
    assert.equal(errorFromResponse(503, '{"code":"storage_full"}', '600').retryAfter, 600)
    const tooLarge = errorFromResponse(413, '{"code":"too_large","max_bytes":1048576}', '60')
    assert.deepEqual([uploadErrorKey(tooLarge), tooLarge.retryAfter, tooLarge.maxBytes], ['too_large', null, 1048576])
    const proxy = errorFromResponse(413, '<html>413 Request Entity Too Large</html>', null)
    assert.deepEqual([uploadErrorKey(proxy), proxy.maxBytes], ['too_large_proxy', null])
    for (const code of ['unsupported_type', 'unreadable', 'too_long', 'rate_limited', 'forbidden', 'timeout', 'bad_request']) {
      assert.equal(uploadErrorKey(errorFromResponse(400, JSON.stringify({ code }), null)), code)
    }
    assert.equal(uploadErrorKey(errorFromResponse(502, '<html>Bad gateway</html>', null)), 'unknown')
    assert.equal(uploadErrorKey(errorFromResponse(400, '{"code":"something_new"}', null)), 'unknown')
    assert.equal(uploadErrorKey(errorFromResponse(401, '{"error":"Not authenticated"}', null)), 'unauthorized')
    assert.equal(uploadErrorKey(new UploadError(0, 'network', 'x')), 'network')
  })

  it('posts the form with the key and reports progress', async () => {
    const { xhr, progress, result } = start({ title: ' Pasta ', text: '' })
    assert.deepEqual([xhr.method, xhr.url, xhr.withCredentials], ['POST', '/api/jobs/upload', true])
    assert.equal(xhr.headers['Idempotency-Key'], 'upload-key-1')
    assert.deepEqual([...xhr.body!.keys()], ['title', 'video'])
    assert.equal(xhr.body!.get('title'), 'Pasta')
    assert.equal((xhr.body!.get('video') as File).name, 'IMG_1.MOV')
    xhr.upload.onprogress?.({ lengthComputable: true, loaded: 50, total: 100 })
    xhr.upload.onprogress?.({ lengthComputable: false, loaded: 0, total: 0 })
    xhr.upload.onprogress?.({ lengthComputable: true, loaded: 100, total: 100 })
    xhr.answer(200, { job_id: 'j1', status: 'queued', url: 'upload:x', queue_position: 1, message: '' })
    assert.equal((await result).job_id, 'j1')
    assert.deepEqual(progress, [0.5, 1])
  })

  it('rejects with the server error, a dropped connection, or a cancel', async () => {
    const refused = start()
    refused.xhr.answer(429, { error: 'Slow down', code: 'rate_limited' }, { 'Retry-After': '20' })
    await assert.rejects(refused.result, (e: unknown) => e instanceof UploadError && e.code === 'rate_limited' && e.retryAfter === 20)

    const dropped = start()
    dropped.xhr.onerror?.()
    await assert.rejects(dropped.result, (e: unknown) => e instanceof UploadError && e.code === 'network')

    const controller = new AbortController()
    const cancelled = start({ signal: controller.signal })
    controller.abort()
    assert.equal(cancelled.xhr.aborted, true)
    await assert.rejects(cancelled.result, (e: unknown) => e instanceof DOMException && e.name === 'AbortError')

    const early = new AbortController()
    early.abort()
    await assert.rejects(start({ signal: early.signal }).result, (e: unknown) => e instanceof DOMException && e.name === 'AbortError')
  })
})
