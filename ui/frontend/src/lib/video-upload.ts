/**
 * Sending a video file to POST /api/jobs/upload (contracts/fixtures/job-upload.v1.json).
 *
 * XMLHttpRequest rather than fetch: fetch reports no upload progress. Every
 * attempt of one upload sends the same Idempotency-Key, so a retry after a
 * dropped response replays the job the server already queued instead of
 * queueing it twice.
 */

/**
 * The server's default max_bytes (95 MiB, under Cloudflare's 100 MB request cap). Each server sets its own and
 * reports it at GET /api/jobs/upload; this applies only until that answer arrives.
 */
export const DEFAULT_MAX_UPLOAD_BYTES = 95 * 1024 * 1024

export interface UploadLimits {
  max_bytes: number
  max_seconds: number
}

/** Statuses whose Retry-After says when the same upload may be sent again. */
const RETRY_AFTER_STATUSES = new Set([409, 429, 503])
/** Longest wait honored from Retry-After; a larger or bad value is capped. */
const MAX_RETRY_AFTER = 15 * 60

/** The fixture's error codes, each with its own message (`import.video.errors.<code>`). */
const KNOWN_CODES = new Set([
  'bad_request', 'forbidden', 'timeout', 'busy', 'too_large', 'unsupported_type',
  'unreadable', 'too_long', 'rate_limited', 'too_many_uploads', 'storage_full',
  // Ours: a 413 without the server's JSON body, sent by a proxy in front of it.
  'too_large_proxy',
])

export interface UploadResult {
  job_id: string
  status: string
  url: string
  queue_position: number
  message: string
}

export class UploadError extends Error {
  readonly status: number
  /** A fixture code, or 'network', 'unauthorized', 'unknown'. */
  readonly code: string
  /** Seconds to wait before sending again (409, 429 and 503 only), else null. */
  readonly retryAfter: number | null
  /** The server's limit, from a too_large answer. */
  readonly maxBytes: number | null

  constructor(status: number, code: string, message: string, retryAfter: number | null = null, maxBytes: number | null = null) {
    super(message)
    this.name = 'UploadError'
    this.status = status
    this.code = code
    this.retryAfter = retryAfter
    this.maxBytes = maxBytes
  }
}

/**
 * A fresh key in the server's alphabet (8-128 of A-Z a-z 0-9 - _). getRandomValues works on a
 * plain-HTTP LAN origin too, where crypto.randomUUID does not exist.
 */
export function newIdempotencyKey(
  fill: (bytes: Uint8Array<ArrayBuffer>) => void = (b) => { crypto.getRandomValues(b) },
  prefix = 'upload-',
): string {
  const bytes = new Uint8Array(16)
  fill(bytes)
  return prefix + Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

/** Retry-After in whole seconds (delta-seconds or an HTTP date), at least 1, capped; null when absent or unreadable. */
export function parseRetryAfter(value: string | null, now: number = Date.now()): number | null {
  const text = value?.trim()
  if (!text) return null
  let seconds: number
  if (/^\d+$/.test(text)) seconds = Number(text)
  else {
    const at = Date.parse(text)
    if (Number.isNaN(at)) return null
    seconds = Math.ceil((at - now) / 1000)
  }
  return Math.min(Math.max(seconds, 1), MAX_RETRY_AFTER)
}

/** The locale key under `import.video.errors` for a failed upload. */
export function uploadErrorKey(error: UploadError): string {
  if (error.status === 401) return 'unauthorized'
  if (error.code === 'network') return 'network'
  return KNOWN_CODES.has(error.code) ? error.code : 'unknown'
}

/** The error for a response that is not 2xx. */
export function errorFromResponse(status: number, body: string, retryAfterHeader: string | null, now?: number): UploadError {
  let code = 'unknown'
  let message = `Upload failed (${status})`
  let maxBytes: number | null = null
  try {
    const data: unknown = JSON.parse(body)
    if (data && typeof data === 'object') {
      const { code: c, error: e, max_bytes: m } = data as { code?: unknown; error?: unknown; max_bytes?: unknown }
      if (typeof c === 'string') code = c
      if (typeof e === 'string' && e) message = e
      if (typeof m === 'number' && Number.isSafeInteger(m) && m > 0) maxBytes = m
    }
  } catch {
    // Not JSON (a proxy's error page): keep the generic message.
  }
  if (status === 401) code = 'unauthorized'
  // The server always answers its 413 with a code; a bare one is a proxy's (Cloudflare caps bodies at 100 MB).
  if (status === 413 && code === 'unknown') code = 'too_large_proxy'
  const retryAfter = RETRY_AFTER_STATUSES.has(status) ? parseRetryAfter(retryAfterHeader, now) : null
  return new UploadError(status, code, message, retryAfter, maxBytes)
}

export interface SendVideoOptions {
  file: Blob
  /** The file's name, sent as the part's filename (the server keeps it for display only). */
  fileName: string
  title?: string
  text?: string
  idempotencyKey: string
  /** Fraction of the body sent, 0 to 1. */
  onProgress?: (fraction: number) => void
  signal?: AbortSignal
  /** For tests. */
  createRequest?: () => XMLHttpRequest
}

/** Sends one attempt. Rejects with UploadError, or with a DOMException named AbortError after `signal` aborts. */
export function sendVideo(opts: SendVideoOptions): Promise<UploadResult> {
  const form = new FormData()
  const title = opts.title?.trim()
  const text = opts.text?.trim()
  if (title) form.append('title', title)
  if (text) form.append('text', text)
  // The file goes last so the text fields arrive before the long part.
  form.append('video', opts.file, opts.fileName || 'video')

  return new Promise((resolve, reject) => {
    if (opts.signal?.aborted) {
      reject(new DOMException('Upload cancelled', 'AbortError'))
      return
    }
    const xhr = opts.createRequest?.() ?? new XMLHttpRequest()
    const onAbort = () => xhr.abort()
    const done = () => opts.signal?.removeEventListener('abort', onAbort)

    xhr.open('POST', '/api/jobs/upload')
    xhr.withCredentials = true
    xhr.setRequestHeader('Idempotency-Key', opts.idempotencyKey)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) opts.onProgress?.(Math.min(e.loaded / e.total, 1))
    }
    xhr.onload = () => {
      done()
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          resolve(JSON.parse(xhr.responseText) as UploadResult)
        } catch {
          reject(new UploadError(xhr.status, 'unknown', 'The server sent an unreadable answer'))
        }
        return
      }
      reject(errorFromResponse(xhr.status, xhr.responseText, xhr.getResponseHeader('Retry-After')))
    }
    xhr.onerror = () => {
      done()
      reject(new UploadError(0, 'network', 'The connection dropped during the upload'))
    }
    xhr.ontimeout = xhr.onerror
    xhr.onabort = () => {
      done()
      reject(new DOMException('Upload cancelled', 'AbortError'))
    }
    opts.signal?.addEventListener('abort', onAbort, { once: true })
    xhr.send(form)
  })
}
