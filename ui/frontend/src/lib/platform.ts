import { isNativeApp } from './native/app-mode.ts'
import { NativeBridgeTimeoutError, NoNativeBridgeError, send, supportsComponent } from './native/bridge.ts'

export type ShareInput = { url: string; title?: string; text?: string }
export type DownloadInput =
  | { bytes: Uint8Array; base64?: never; url?: never; filename: string; mimeType: string }
  | { base64: string; bytes?: never; url?: never; filename: string; mimeType: string }
  | { url: string; bytes?: never; base64?: never; filename?: never; mimeType?: never }
export type PlatformErrorCode = 'invalidUrl' | 'copyFailed' | 'shareFailed' | 'downloadFailed' | 'openFailed'

export class PlatformError extends Error {
  name = 'PlatformError'
  readonly code: PlatformErrorCode

  constructor(code: PlatformErrorCode, options?: ErrorOptions) {
    super(code, options)
    this.code = code
  }
}

type Reply = Record<string, unknown>

/** True when native handled it; false to fall back. Throws `refused` when native refused or broke. */
async function viaNative(component: string, refused: PlatformErrorCode, call: () => Promise<Reply>): Promise<boolean> {
  if (!isNativeApp() || !supportsComponent(component)) return false
  let reply: Reply
  try {
    reply = await call()
  } catch (error) {
    if (error instanceof NoNativeBridgeError || error instanceof NativeBridgeTimeoutError) return false
    throw new PlatformError(refused, { cause: error })
  }
  if (reply.ok !== true) throw new PlatformError(refused)
  return true
}

function httpUrl(raw: string): URL {
  let url: URL
  try {
    url = new URL(raw, typeof window === 'undefined' ? undefined : window.location.href)
  } catch (error) {
    throw new PlatformError('invalidUrl', { cause: error })
  }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') throw new PlatformError('invalidUrl')
  return url
}

function sameOriginUrl(raw: string): string {
  const url = httpUrl(raw)
  const here = new URL(window.location.href)
  if (url.protocol !== here.protocol || url.host !== here.host || url.username || url.password) throw new PlatformError('invalidUrl')
  return url.href
}

// A focus trap would pull focus back out of a textarea appended to <body>.
function copyWithTextarea(text: string): boolean {
  if (typeof document === 'undefined' || typeof document.execCommand !== 'function') return false
  const active = document.activeElement as HTMLElement | null
  const selection = document.getSelection()
  const ranges = selection ? Array.from({ length: selection.rangeCount }, (_, i) => selection.getRangeAt(i)) : []
  const host = active?.closest?.('[role="dialog"], [role="alertdialog"]') ?? document.body
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.setAttribute('aria-hidden', 'true')
  area.style.cssText = 'position:fixed;top:0;left:0;opacity:0;font-size:16px'
  host.appendChild(area)
  try {
    area.focus({ preventScroll: true })
    area.select()
    area.setSelectionRange(0, text.length)
    return document.execCommand('copy') === true
  } catch {
    return false
  } finally {
    area.remove()
    active?.focus?.({ preventScroll: true })
    if (selection) {
      selection.removeAllRanges()
      for (const range of ranges) selection.addRange(range)
    }
  }
}

async function writeClipboard(text: string): Promise<void> {
  if (await viaNative('clipboard', 'copyFailed', () => send('clipboard', 'write', { text }))) return
  const clipboard = typeof navigator === 'undefined' ? undefined : navigator.clipboard
  if (typeof clipboard?.writeText === 'function') {
    try {
      await clipboard.writeText(text)
      return
    } catch {
      // Insecure origin, denied permission or no user activation: try the legacy path.
    }
  }
  if (!copyWithTextarea(text)) throw new PlatformError('copyFailed')
}

function toBase64(bytes: Uint8Array): string {
  let binary = ''
  for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(binary)
}

function clickAnchor(href: string, filename: string): void {
  const anchor = document.createElement('a')
  anchor.href = href
  anchor.download = filename
  anchor.rel = 'noopener'
  anchor.style.display = 'none'
  document.body.appendChild(anchor)
  try {
    anchor.click()
  } finally {
    anchor.remove()
  }
}

async function download(input: DownloadInput): Promise<void> {
  const sources = [input.bytes, input.base64, input.url].filter((source) => source !== undefined).length
  if (sources !== 1) throw new TypeError('download needs exactly one of bytes, base64 or url')
  if (input.url !== undefined) {
    if (input.filename !== undefined || input.mimeType !== undefined) throw new TypeError('a url download keeps the server filename')
    const url = sameOriginUrl(input.url)
    if (await viaNative('download', 'downloadFailed', () => send('download', 'save', { url }))) return
    clickAnchor(url, '')
    return
  }
  const { filename, mimeType } = input
  if (!filename || !mimeType) throw new TypeError('an inline download needs a filename and a mime type')
  const base64 = () => input.base64 ?? toBase64(input.bytes)
  if (await viaNative('download', 'downloadFailed', () => send('download', 'save', { base64: base64(), filename, mimeType }))) return
  // A WebView cannot save a blob: URL.
  if (isNativeApp()) throw new PlatformError('downloadFailed')
  let objectUrl: string
  try {
    const bytes = input.bytes ? new Uint8Array(input.bytes) : Uint8Array.from(atob(input.base64), (char) => char.charCodeAt(0))
    objectUrl = URL.createObjectURL(new Blob([bytes], { type: mimeType }))
  } catch (error) {
    throw new PlatformError('downloadFailed', { cause: error })
  }
  try {
    clickAnchor(objectUrl, filename)
  } finally {
    URL.revokeObjectURL(objectUrl)
  }
}

/** A server-relative path (for example a share link) as an absolute URL on this origin. */
export function absoluteUrl(path: string): string {
  return new URL(path, window.location.origin).href
}

export const platform = {
  clipboard: { write: writeClipboard },

  /** The app's share sheet when it has one; otherwise copies the link. Resolves with what happened. */
  async share({ url, title, text }: ShareInput): Promise<'opened' | 'copied'> {
    const href = httpUrl(url).href
    const data = { url: href, ...(title === undefined ? {} : { title }), ...(text === undefined ? {} : { text }) }
    if (await viaNative('share', 'shareFailed', () => send('share', 'open', data))) return 'opened'
    await writeClipboard(href)
    return 'copied'
  },

  /** The app's system browser. Browser pages have no caller: they use a target="_blank" anchor. */
  async openExternal(url: string): Promise<void> {
    const href = httpUrl(url).href
    if (await viaNative('browser', 'openFailed', () => send('browser', 'open', { url: href }))) return
    // Never window.open: in a WebView it loads the link in the signed-in WebView (Android) or needs pop-ups (iOS).
    throw new PlatformError('openFailed')
  },

  download,
}
