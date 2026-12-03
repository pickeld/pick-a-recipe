import { nativeAppInfo } from './app-mode.ts'
import { APP_EVENT_SINCE, BRIDGE_API_LEVEL, COMPONENTS, COMPONENT_EVENTS, COMPONENT_SINCE } from './bridge-types.ts'
import type { BridgePayloadMap, ComponentName, EventName } from './bridge-types.ts'

type Payload = Record<string, unknown>

export type BridgeEnvelope = {
  id: string
  component: ComponentName
  event: EventName
  data: Payload & { metadata: { url: string; v: number } }
}

export interface NativeBridgeAdapter {
  readonly supportedComponents?: readonly string[]
  isAvailable(): boolean
  send(message: BridgeEnvelope): void
}

export type AppEventName = (typeof COMPONENT_EVENTS)['app'][number]

type CallArgs = {
  [C in ComponentName]: {
    [E in keyof BridgePayloadMap[C] & EventName]: [component: C, event: E, data: BridgePayloadMap[C][E]]
  }[keyof BridgePayloadMap[C] & EventName]
}[ComponentName]

type Listener = (data: Payload) => void

type Pending = {
  component: ComponentName
  event: EventName
  resolve: (data: Payload) => void
  reject: (error: unknown) => void
  timer: ReturnType<typeof setTimeout>
}

declare global {
  interface Window {
    webkit?: { messageHandlers?: { par?: { postMessage(message: unknown): void } } }
    ParBridge?: { postMessage(message: string): void }
    __par?: { receive: typeof receive; emit: typeof emit }
  }
}

export class NoNativeBridgeError extends Error {
  name = 'NoNativeBridgeError'

  constructor(message = 'No native bridge handler is available') {
    super(message)
  }
}

export class NativeBridgeTimeoutError extends Error {
  name = 'NativeBridgeTimeoutError'
}

export type SendOptions = { timeoutMs?: number }

const REPLY_TIMEOUT_MS = 5000
// setTimeout fires at once for anything longer.
const MAX_TIMEOUT_MS = 2 ** 31 - 1
const pending = new Map<string, Pending>()
const listeners = new Map<AppEventName, Set<Listener>>()
let adapter: NativeBridgeAdapter | null = null
let nextId = 0

// Not randomUUID: it needs a secure context, and plain-HTTP LAN servers are supported.
function randomPrefix(): string {
  const bytes = new Uint8Array(8)
  if (typeof globalThis.crypto?.getRandomValues === 'function') globalThis.crypto.getRandomValues(bytes)
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256)
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('')
}

const idPrefix = randomPrefix()

export function reportListenerError(error: unknown): void {
  if (typeof reportError === 'function') reportError(error)
  else
    queueMicrotask(() => {
      throw error
    })
}

const isRecord = (value: unknown): value is Payload =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const isComponent = (value: unknown): value is ComponentName =>
  typeof value === 'string' && (COMPONENTS as readonly string[]).includes(value)

const isAppEvent = (value: unknown): value is AppEventName =>
  typeof value === 'string' && (COMPONENT_EVENTS.app as readonly string[]).includes(value)

const currentWindow = (): Window | undefined => (typeof window === 'undefined' ? undefined : window)

function defaultTransport(): ((message: BridgeEnvelope) => void) | null {
  const w = currentWindow()
  const ios = w?.webkit?.messageHandlers?.par
  if (typeof ios?.postMessage === 'function') return (message) => ios.postMessage(message)
  const android = w?.ParBridge
  if (typeof android?.postMessage === 'function') return (message) => android.postMessage(JSON.stringify(message))
  return null
}

const defaultAdapter: NativeBridgeAdapter = {
  get supportedComponents() {
    const declared = typeof document === 'undefined' ? null : document.documentElement.getAttribute('data-bridge-components')
    return declared === null ? undefined : declared.split(/\s+/).filter(Boolean)
  },
  isAvailable: () => defaultTransport() !== null,
  send(message) {
    const transport = defaultTransport()
    if (!transport) throw new NoNativeBridgeError()
    transport(message)
  },
}

function availableAdapter(): NativeBridgeAdapter | null {
  const w = currentWindow()
  if (!w || w.top !== w) return null
  const active = adapter ?? defaultAdapter
  return active.isAvailable() ? active : null
}

function envelope(component: ComponentName, event: EventName, data: Payload): BridgeEnvelope {
  const metadata = { url: currentWindow()?.location.href ?? '', v: BRIDGE_API_LEVEL }
  return { id: `${idPrefix}-${++nextId}`, component, event, data: { ...data, metadata } }
}

function take(id: string): Pending | undefined {
  const entry = pending.get(id)
  if (entry) clearTimeout(entry.timer)
  pending.delete(id)
  return entry
}

export function installNativeBridge(): void {
  const w = currentWindow()
  if (w && w.top === w) w.__par = { receive, emit }
}

export function setAdapter(next: NativeBridgeAdapter | null): void {
  adapter = next
}

export function hasNativeTransport(): boolean {
  return availableAdapter() !== null
}

/** The app's UA bridge level must reach the component's `since`; a declared component list narrows that further. */
export function supportsComponent(component: string): boolean {
  if (!isComponent(component) || !hasNativeTransport()) return false
  const bridge = nativeAppInfo()?.bridge ?? 0
  if (!Number.isSafeInteger(bridge) || bridge < COMPONENT_SINCE[component]) return false
  const declared = adapter?.supportedComponents ?? defaultAdapter.supportedComponents
  return declared ? declared.includes(component) : true
}

/** The app's UA bridge level must reach the root event's `since`. */
export function supportsAppEvent(event: AppEventName): boolean {
  if (!hasNativeTransport()) return false
  const bridge = nativeAppInfo()?.bridge ?? 0
  return Number.isSafeInteger(bridge) && bridge >= APP_EVENT_SINCE[event]
}

/**
 * Waits for exactly one reply, for 5 s unless `timeoutMs` says otherwise. Never throws: every failure,
 * including a timeout or an invalid `timeoutMs`, rejects the promise.
 */
export async function send(...args: [...CallArgs, SendOptions?]): Promise<Payload> {
  const [component, event, data, { timeoutMs = REPLY_TIMEOUT_MS } = {}] = args
  if (!Number.isSafeInteger(timeoutMs) || timeoutMs < 1 || timeoutMs > MAX_TIMEOUT_MS) {
    throw new RangeError(`timeoutMs must be an integer from 1 to ${MAX_TIMEOUT_MS}`)
  }
  const target = availableAdapter()
  if (!target) throw new NoNativeBridgeError()
  const message = envelope(component, event, data)
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(message.id)
      reject(new NativeBridgeTimeoutError(`No native reply to ${component}/${event} within ${timeoutMs} ms`))
    }, timeoutMs)
    pending.set(message.id, { component, event, resolve, reject, timer })
    try {
      target.send(message)
    } catch (error) {
      take(message.id)
      reject(error)
    }
  })
}

/** Fire and forget. Never throws: returns false when there is no transport or the message cannot be serialized or posted. */
export function post(...args: CallArgs): boolean {
  const [component, event, data] = args
  try {
    const target = availableAdapter()
    if (!target) return false
    target.send(envelope(component, event, data))
    return true
  } catch {
    return false
  }
}

export function receive(message: unknown): void {
  let reply = message
  if (typeof reply === 'string') {
    try {
      reply = JSON.parse(reply)
    } catch {
      return
    }
  }
  if (!isRecord(reply) || !isRecord(reply.data) || typeof reply.id !== 'string') return
  const entry = pending.get(reply.id)
  if (!entry || reply.component !== entry.component || reply.event !== entry.event) return
  if (!(COMPONENT_EVENTS[entry.component] as readonly string[]).includes(entry.event)) return
  take(reply.id)
  entry.resolve(reply.data)
}

export function emit(event: unknown, data: unknown = {}): void {
  if (!isAppEvent(event) || !isRecord(data)) return
  for (const listener of [...(listeners.get(event) ?? [])]) {
    try {
      listener(data)
    } catch (error) {
      reportListenerError(error)
    }
  }
}

export function on<E extends AppEventName>(event: E, listener: (data: BridgePayloadMap['app'][E]) => void): () => void {
  const set = listeners.get(event) ?? new Set<Listener>()
  const stored = listener as Listener
  listeners.set(event, set.add(stored))
  return () => {
    set.delete(stored)
  }
}
