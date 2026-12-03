/**
 * One user's queue of shopping edits not yet on the server.
 *
 * An edit counts as queued only once it is stored on the device. The queue
 * goes to the server only after the server confirms its owner is the one
 * signed in: sent under anyone else's session, it would edit their list.
 */
import { enqueue, remapTempId, type QueuedOp } from './shopping-queue.ts'

export type SyncResult = { id?: number; ok: boolean; stale?: boolean }

export type OutboxIO = {
  load(): Promise<QueuedOp[] | undefined>
  /** Resolves false when the owner's data was purged; rejects when storage failed. */
  save(ops: QueuedOp[]): Promise<boolean>
  /** True only when the server says the owner is signed in now. */
  ownerSignedIn(): Promise<boolean>
  sync(ops: QueuedOp[]): Promise<{ results: SyncResult[] }>
  /** True when the server refused the batch, as opposed to never seeing it. */
  refused(error: unknown): boolean
}

/** `held`: nothing went out (offline, or not the owner's session); the queue is kept. */
export type FlushOutcome = 'held' | { sent: number; stale: number } | { refused: unknown }

export class Outbox {
  ops: QueuedOp[] = []
  readonly ready: Promise<void>
  private listeners = new Set<() => void>()
  private writes: Promise<unknown> = Promise.resolve()
  private flushing: Promise<FlushOutcome> | null = null
  private tempIds = -1
  private io: OutboxIO

  constructor(io: OutboxIO) {
    this.io = io
    this.ready = this.serially(async () => {
      const ops = (await io.load()) ?? []
      this.tempIds = Math.min(-1, ...ops.flatMap((op) => (op.op === 'add' ? [op.temp_id - 1] : [])))
      this.set(ops)
    })
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => void this.listeners.delete(listener)
  }

  snapshot = () => this.ops

  nextTempId(): number {
    return this.tempIds--
  }

  /** Resolves false, leaving the queue as it was, when the edit could not be stored. */
  push(op: QueuedOp): Promise<boolean> {
    return this.serially(async () => {
      const next = enqueue(this.ops, op)
      if (!(await this.store(next))) return false
      this.set(next)
      return true
    })
  }

  flush(): Promise<FlushOutcome> {
    this.flushing ??= this.send().finally(() => {
      this.flushing = null
    })
    return this.flushing
  }

  private async send(): Promise<FlushOutcome> {
    await this.ready
    const sending = this.ops
    if (!sending.length || !(await this.io.ownerSignedIn())) return 'held'
    let results: SyncResult[]
    try {
      results = (await this.io.sync(sending)).results
    } catch (error) {
      if (!this.io.refused(error)) return 'held'
      // Retrying a batch the server refused would fail forever.
      await this.serially(() => this.settle(this.ops.filter((op) => !sending.includes(op))))
      return { refused: error }
    }
    await this.serially(() => {
      let rest = this.ops.filter((op) => !sending.includes(op))
      sending.forEach((op, i) => {
        const id = results[i]?.ok ? results[i].id : undefined
        if (op.op === 'add' && id) rest = remapTempId(rest, op.temp_id, id)
      })
      return this.settle(rest)
    })
    return { sent: sending.length, stale: results.filter((r) => r?.stale).length }
  }

  // What was sent is gone either way; a failed save only leaves it on the device until the next one.
  private async settle(rest: QueuedOp[]): Promise<void> {
    await this.store(rest)
    this.set(rest)
  }

  private async store(ops: QueuedOp[]): Promise<boolean> {
    try {
      return await this.io.save(ops)
    } catch {
      return false
    }
  }

  private set(ops: QueuedOp[]): void {
    this.ops = ops
    this.listeners.forEach((listener) => listener())
  }

  private serially<T>(step: () => Promise<T>): Promise<T> {
    const next = this.writes.then(step)
    this.writes = next.catch(() => undefined)
    return next
  }
}
