import { isNativeApp } from './native/app-mode.ts'
import { NativeBridgeTimeoutError, NoNativeBridgeError, post, send, supportsComponent } from './native/bridge.ts'
import type { HapticPlayPayload, PushEnablePayload, VoiceStatusPayload } from './native/bridge-types.ts'

export type ShareInput = { url: string; title?: string; text?: string }
export type DownloadInput =
  | { bytes: Uint8Array; base64?: never; url?: never; filename: string; mimeType: string }
  | { base64: string; bytes?: never; url?: never; filename: string; mimeType: string }
  | { url: string; bytes?: never; base64?: never; filename?: never; mimeType?: never }
export type HapticStyle = HapticPlayPayload['style']
export type PlatformErrorCode = 'invalidUrl' | 'copyFailed' | 'shareFailed' | 'downloadFailed' | 'openFailed' | 'wakeLockFailed'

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

type Release = () => Promise<void>

function once(release: Release): Release {
  let released: Promise<void> | null = null
  return () => (released ??= release())
}

const nativeWakeLock = () => isNativeApp() && supportsComponent('wakeLock')
const browserWakeLock = (): WakeLock | undefined =>
  typeof navigator !== 'undefined' && 'wakeLock' in navigator ? navigator.wakeLock : undefined
const leasePrefix = Math.random().toString(36).slice(2, 10)
let leases = 0

/**
 * Keeps the screen on until the returned release runs; rejects with wakeLockFailed when nothing was acquired.
 * The app's lease also works on plain HTTP. `onRelease` reports a browser lock the system dropped.
 */
async function acquireWakeLock(onRelease?: () => void): Promise<Release> {
  if (nativeWakeLock()) {
    const leaseId = `${leasePrefix}-${++leases}`
    const release = once(async () => {
      await send('wakeLock', 'set', { enabled: false, leaseId }).catch(() => undefined)
    })
    let cause: unknown
    try {
      if ((await send('wakeLock', 'set', { enabled: true, leaseId })).ok === true) return release
    } catch (error) {
      cause = error
    }
    // Anything but a clear grant may still leave the lease held: a late acknowledgement or a malformed reply.
    void release()
    throw new PlatformError('wakeLockFailed', { cause })
  }
  const wakeLock = browserWakeLock()
  if (!wakeLock) throw new PlatformError('wakeLockFailed')
  let sentinel: WakeLockSentinel
  try {
    sentinel = await wakeLock.request('screen')
  } catch (error) {
    throw new PlatformError('wakeLockFailed', { cause: error })
  }
  if (onRelease) sentinel.addEventListener('release', () => onRelease(), { once: true })
  return once(async () => {
    if (!sentinel.released) await sentinel.release().catch(() => undefined)
  })
}

const VIBRATION: Record<HapticStyle, number | number[]> = {
  light: 10,
  medium: 20,
  heavy: 40,
  selection: 5,
  success: [20, 60, 20],
  warning: [300, 150, 300],
  error: [60, 40, 60, 40, 60],
}

/** Resolves true once the pattern is handed off; never waits for the app. */
async function playHaptic(style: HapticStyle): Promise<boolean> {
  if (isNativeApp() && supportsComponent('haptic')) return post('haptic', 'play', { style })
  if (typeof navigator === 'undefined' || typeof navigator.vibrate !== 'function') return false
  try {
    return navigator.vibrate(VIBRATION[style])
  } catch {
    return false
  }
}

/**
 * False while the page is hidden (another tab, or the app in the background) and outside a document.
 * In the app every tab is its own WebView; only the tab on screen reports 'visible'.
 */
export function isPageVisible(): boolean {
  return typeof document !== 'undefined' && document.visibilityState === 'visible'
}

/** Calls `listener` on every visibility change until the returned function runs. */
export function subscribePageVisibility(listener: () => void): () => void {
  if (typeof document === 'undefined') return () => {}
  const doc = document
  doc.addEventListener('visibilitychange', listener)
  return () => doc.removeEventListener('visibilitychange', listener)
}

/**
 * True when socket-driven toasts go to the app's `toast.show`: every tab's WebView gets the event,
 * hidden or not, and the app shows one toast per key. Otherwise sonner shows them.
 */
export function hasNativeToast(): boolean {
  return isNativeApp() && supportsComponent('toast')
}

/** A server-relative path (for example a share link) as an absolute URL on this origin. */
export function absoluteUrl(path: string): string {
  return new URL(path, window.location.origin).href
}

export type PushLanguage = PushEnablePayload['lang']
export type AppPushPermission = 'granted' | 'denied' | 'default'
/** What the app reports for this device: whether it can push at all, and whether it does now. */
export type AppPushStatus = { supported: boolean; enabled: boolean; permission: AppPushPermission }

/** A refused `push.enable` or `push.disable`; `code` is the app's error code, or `failed`. */
export class AppPushError extends Error {
  name = 'AppPushError'
  readonly code: string

  constructor(code: string, options?: ErrorOptions) {
    super(code, options)
    this.code = code
  }
}

/**
 * How long `push.enable` and `push.disable` may take: the permission prompt, a UnifiedPush
 * distributor's own screen, the relay and the server all come before the reply.
 */
export const PUSH_CHANGE_TIMEOUT_MS = 2 * 60 * 1000
const PERMISSIONS: readonly AppPushPermission[] = ['granted', 'denied', 'default']
const ERROR_CODE = /^[a-z][a-z0-9_]{0,63}$/

/** The app's notifications replace web push in app mode: its WebViews run no service worker. */
const nativePush = () => isNativeApp() && supportsComponent('push')

export function pushLanguage(lang: string): PushLanguage {
  return lang.toLowerCase().startsWith('he') ? 'he' : 'en'
}

async function appPushStatus(): Promise<AppPushStatus> {
  const unsupported: AppPushStatus = { supported: false, enabled: false, permission: 'default' }
  if (!nativePush()) return unsupported
  let reply: Reply
  try {
    reply = await send('push', 'status', {})
  } catch {
    return unsupported
  }
  if (reply.ok !== true) return unsupported
  const permission = PERMISSIONS.find((value) => value === reply.permission) ?? 'default'
  return { supported: reply.supported === true, enabled: reply.enabled === true, permission }
}

async function changeAppPush(call: () => Promise<Reply>): Promise<void> {
  if (!nativePush()) throw new AppPushError('unsupported')
  let reply: Reply
  try {
    reply = await call()
  } catch (error) {
    throw new AppPushError('failed', { cause: error })
  }
  if (reply.ok === true) return
  throw new AppPushError(typeof reply.error === 'string' && ERROR_CODE.test(reply.error) ? reply.error : 'failed')
}

/** Best effort: the app moves its own subscription to [lang]; nothing waits for it. */
function syncAppPushLanguage(lang: string): boolean {
  return nativePush() && post('push', 'language', { lang: pushLanguage(lang) })
}

export type VoiceLang = VoiceStatusPayload['lang']
export type VoiceListenReason = 'ok' | 'no_model' | 'unsupported' | 'permission'
/** What the app can do for [lang] on this device. All false outside the app or below bridge level 4. */
export type VoiceStatus = {
  speak: boolean
  listen: boolean
  permission: AppPushPermission
  listenReason: VoiceListenReason
  modelDownload: boolean
}
export type VoiceErrorCode = 'unavailable' | 'permission_denied' | 'no_match' | 'timeout' | 'busy' | 'stopped' | 'failed'
export type VoiceHeard = { transcript: string; alternatives: string[] }

/** A refused `voice.*` call; `code` is the app's error code, or `failed`. */
export class VoiceError extends Error {
  name = 'VoiceError'
  readonly code: VoiceErrorCode

  constructor(code: VoiceErrorCode, options?: ErrorOptions) {
    super(code, options)
    this.code = code
  }
}

export const VOICE_TEXT_MAX = 4000
export const VOICE_LISTEN_MIN_MS = 1000
export const VOICE_LISTEN_MAX_MS = 15000
/** A speak replies once speech ends: 5 s plus 120 ms a character, at most 3 minutes. */
export const voiceSpeakTimeoutMs = (text: string) => Math.min(3 * 60 * 1000, 5000 + 120 * text.length)
/** A first listen may show a rationale and the system prompt before the window opens. */
export const voiceListenTimeoutMs = (maxMs: number) => maxMs + 2 * 60 * 1000
const VOICE_ERRORS: readonly VoiceErrorCode[] = ['unavailable', 'permission_denied', 'no_match', 'timeout', 'busy', 'stopped', 'failed']
const LISTEN_REASONS: readonly VoiceListenReason[] = ['ok', 'no_model', 'unsupported', 'permission']

/** No Web Speech API in browsers: it often sends audio to a server. */
const nativeVoice = () => isNativeApp() && supportsComponent('voice')

async function voiceCall(call: () => Promise<Reply>): Promise<Reply> {
  if (!nativeVoice()) throw new VoiceError('unavailable')
  let reply: Reply
  try {
    reply = await call()
  } catch (error) {
    throw new VoiceError('failed', { cause: error })
  }
  if (reply.ok === true) return reply
  throw new VoiceError(VOICE_ERRORS.find((code) => code === reply.error) ?? 'failed')
}

async function voiceStatus(lang: VoiceLang): Promise<VoiceStatus> {
  const none: VoiceStatus = { speak: false, listen: false, permission: 'default', listenReason: 'unsupported', modelDownload: false }
  let reply: Reply
  try {
    reply = await voiceCall(() => send('voice', 'status', { lang }))
  } catch {
    return none
  }
  const listen = reply.listen === true
  const reason = LISTEN_REASONS.find((value) => value === reply.listenReason) ?? (listen ? 'ok' : 'unsupported')
  return {
    speak: reply.speak === true,
    listen,
    permission: PERMISSIONS.find((value) => value === reply.permission) ?? 'default',
    listenReason: listen ? 'ok' : reason === 'ok' ? 'unsupported' : reason,
    modelDownload: reply.modelDownload === true,
  }
}

async function voiceSpeak(text: string, lang: VoiceLang): Promise<{ interrupted: boolean }> {
  const said = text.slice(0, VOICE_TEXT_MAX)
  const reply = await voiceCall(() => send('voice', 'speak', { text: said, lang }, { timeoutMs: voiceSpeakTimeoutMs(said) }))
  return { interrupted: reply.interrupted === true }
}

async function voiceListen(lang: VoiceLang, maxMs: number): Promise<VoiceHeard> {
  const span = Math.round(Math.max(VOICE_LISTEN_MIN_MS, Math.min(VOICE_LISTEN_MAX_MS, maxMs)))
  const reply = await voiceCall(() => send('voice', 'listen', { lang, maxMs: span }, { timeoutMs: voiceListenTimeoutMs(span) }))
  const alternatives = Array.isArray(reply.alternatives) ? reply.alternatives.filter((a): a is string => typeof a === 'string') : []
  return { transcript: typeof reply.transcript === 'string' ? reply.transcript : '', alternatives }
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

  /**
   * Plain text through a share sheet. The app's sheet (bridge level 1) needs a link, so [url] follows the text
   * there; a browser gets navigator.share with the text alone; otherwise the text is copied.
   */
  async shareText({ text, title, url }: ShareInput & { text: string }): Promise<'opened' | 'copied' | 'cancelled'> {
    const href = httpUrl(url).href
    const data = { url: href, text, ...(title === undefined ? {} : { title }) }
    if (await viaNative('share', 'shareFailed', () => send('share', 'open', data))) return 'opened'
    const nav = typeof navigator === 'undefined' ? undefined : navigator
    if (!isNativeApp() && typeof nav?.share === 'function') {
      try {
        await nav.share({ text, ...(title === undefined ? {} : { title }) })
        return 'opened'
      } catch (error) {
        if (error instanceof Error && error.name === 'AbortError') return 'cancelled'
        // Not allowed here (no user gesture, an insecure origin): copy instead.
      }
    }
    await writeClipboard(text)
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

  wakeLock: { isSupported: () => nativeWakeLock() || browserWakeLock() !== undefined, acquire: acquireWakeLock },

  haptic: { play: playHaptic },

  /** The app's own notifications (bridge level 3). The browser's web push stays in lib/push.ts. */
  push: {
    isAvailable: nativePush,
    status: appPushStatus,
    enable: (lang: string) =>
      changeAppPush(() => send('push', 'enable', { lang: pushLanguage(lang) }, { timeoutMs: PUSH_CHANGE_TIMEOUT_MS })),
    disable: () => changeAppPush(() => send('push', 'disable', {}, { timeoutMs: PUSH_CHANGE_TIMEOUT_MS })),
    syncLanguage: syncAppPushLanguage,
  },

  /** The app's on-device speech (bridge level 4). Transcripts stay in the page: never logged, never sent. */
  voice: {
    isAvailable: nativeVoice,
    status: voiceStatus,
    speak: voiceSpeak,
    listen: voiceListen,
    /** Fire-and-forget: a pending speak replies interrupted, a pending listen `stopped`. */
    stop: () => nativeVoice() && post('voice', 'stop', {}),
    downloadModel: async (lang: VoiceLang) => void (await voiceCall(() => send('voice', 'downloadModel', { lang }))),
    openSettings: () => nativeVoice() && post('voice', 'openSettings', {}),
  },
}
