/**
 * Socket.IO singleton + React hooks.
 *
 * The backend emits:
 *  - room "job_{job_id}": progress/completion events for one job
 *  - room "user_{username}": user-scoped events (recipe previews, approvals)
 * Joining the implicit default namespace is enough — Flask puts each
 * connection into its user room on connect (see app.py socket handlers).
 */
import { useEffect } from 'react'
import { io, type Socket } from 'socket.io-client'
import { isNativeApp } from './native/app-mode.ts'
import { on } from './native/bridge.ts'
import { isPageVisible, subscribePageVisibility } from './platform.ts'
import type {
  ClientToServerEvents,
  JobStatus,
  JobTransitionPayload,
  ServerToClientEvents,
} from '../types.ts'

export type PickARecipeSocket = Socket<ServerToClientEvents, ClientToServerEvents>
type SocketFactory = (options: { autoConnect: boolean }) => PickARecipeSocket

export const HIDDEN_IDLE_MS = 60_000
export const RESUME_QUERY_PREFIXES = [['jobs'], ['job'], ['pending-uploads'], ['tasks']] as const
// visibilitychange and the shell's appResumed report the same return a moment apart.
export const RESUME_FOLD_MS = 1_000

const defaultFactory: SocketFactory = ({ autoConnect }) =>
  io({
    // Same origin in prod; Vite proxies /socket.io in dev
    withCredentials: true,
    transports: ['websocket', 'polling'],
    autoConnect,
  })

let createSocket = defaultFactory
let socket: PickARecipeSocket | null = null
let idle = false
let reconnected: (() => void) | null = null

export function getSocket(): PickARecipeSocket {
  if (socket) return socket
  // A page that mounts while the app is idle gets a socket that waits for the resume.
  const s = createSocket({ autoConnect: !idle })
  // Rooms and missed events come back only with a new connection; the page load's own connect fetched already.
  let first = !idle
  s.on('connect', () => {
    if (!first) reconnected?.()
    first = false
  })
  socket = s
  return s
}

/** For tests: replaces how the singleton is made and forgets the current one. */
export function setSocketFactory(factory: SocketFactory | null): void {
  createSocket = factory ?? defaultFactory
  socket = null
  idle = false
}

/**
 * Mount once. Every reconnect refetches whatever the socket may have missed.
 * In the app, a WebView hidden for 60 s also drops its connection (iOS
 * suspends it anyway); coming back on screen, or the shell's appResumed,
 * reconnects and refetches.
 */
export function installSocketLifecycle(invalidate: (key: readonly string[]) => void): () => void {
  const refetch = () => {
    for (const key of RESUME_QUERY_PREFIXES) invalidate(key)
  }
  reconnected = refetch
  const offNative = isNativeApp() ? idleWhileHidden(refetch) : () => {}
  return () => {
    if (reconnected === refetch) reconnected = null
    offNative()
  }
}

function idleWhileHidden(refetch: () => void): () => void {
  let timer: ReturnType<typeof setTimeout> | null = null
  let folding: ReturnType<typeof setTimeout> | null = null

  const cancel = () => {
    if (timer !== null) clearTimeout(timer)
    timer = null
  }
  const startGrace = () => {
    cancel()
    timer = setTimeout(() => {
      timer = null
      if (isPageVisible()) return
      idle = true
      socket?.disconnect()
    }, HIDDEN_IDLE_MS)
  }
  const wake = () => {
    idle = false
    if (socket && !socket.active) socket.connect()
  }
  // Refetches even when the socket stayed connected; a reconnect refetches again once it is back in its rooms.
  const resume = () => {
    cancel()
    wake()
    if (folding === null) {
      refetch()
      folding = setTimeout(() => (folding = null), RESUME_FOLD_MS)
    }
    if (!isPageVisible()) startGrace()
  }

  const offVisibility = subscribePageVisibility(() => (isPageVisible() ? resume() : startGrace()))
  const offResumed = on('appResumed', resume)
  if (!isPageVisible()) startGrace()
  return () => {
    cancel()
    if (folding !== null) clearTimeout(folding)
    folding = null
    offVisibility()
    offResumed()
    if (idle) wake()
  }
}

/**
 * Subscribe to a socket event for the lifetime of the component.
 * Handler identity changes are safe — re-attached on change without
 * reconnecting.
 */
export function useSocketEvent<K extends keyof ServerToClientEvents>(
  event: K,
  handler: (...args: Parameters<ServerToClientEvents[K]>) => void,
): void {
  useEffect(() => {
    // socket.io's generic overload doesn't resolve through mapped key K;
    // this structural view keeps handler fully typed at call sites.
    const s = getSocket() as unknown as {
      on(event: string, listener: (...args: never[]) => void): typeof s
      off(event: string, listener: (...args: never[]) => void): typeof s
    }
    const wrapped = handler as unknown as (...args: never[]) => void
    s.on(event, wrapped)
    return () => {
      s.off(event, wrapped)
    }
  }, [event, handler])
}

/**
 * The backend emits one event per state transition, named `job_<status>`
 * (job_running, job_awaiting_approval, ...). They share one payload shape,
 * so this hook types them without per-call casts in pages.
 */
export function useTransitionEvent(
  status: JobStatus,
  handler: (p: JobTransitionPayload) => void,
): void {
  useRawSocketEvent(`job_${status}`, handler)
}

function useRawSocketEvent(
  event: string,
  handler: (...args: never[]) => void,
): void {
  useEffect(() => {
    const s = getSocket() as unknown as PickARecipeSocket & {
      on(event: string, listener: (...args: never[]) => void): unknown
      off(event: string, listener: (...args: never[]) => void): unknown
    }
    s.on(event, handler)
    return () => {
      s.off(event, handler)
    }
  }, [event, handler])
}

/**
 * Rooms belong to one server-side connection, so this joins on every connect.
 * Room commands are sent only while connected: socket.io would buffer them and
 * replay a stale one after a reconnect.
 */
export function joinJobRoom(s: PickARecipeSocket, jobId: string, onSubscribed?: () => void): () => void {
  const join = () => {
    s.emit('subscribe_job', jobId)
  }
  const subscribed = (p: { job_id: string; status: string }) => {
    if (p.job_id === jobId) onSubscribed?.()
  }
  s.on('connect', join)
  s.on('subscribed', subscribed)
  if (s.connected) join()
  return () => {
    s.off('connect', join)
    s.off('subscribed', subscribed)
    if (s.connected) s.emit('unsubscribe_job', jobId)
  }
}

/** Join a job room; re-subscribes if jobId changes. */
export function useJobRoom(
  jobId: string | undefined,
  opts?: { onSubscribed?: () => void },
): void {
  useEffect(() => {
    if (!jobId) return
    return joinJobRoom(getSocket(), jobId, () => opts?.onSubscribed?.())
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId])
}
