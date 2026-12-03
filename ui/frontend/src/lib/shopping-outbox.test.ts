import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { Outbox, type OutboxIO } from './shopping-outbox.ts'
import type { QueuedOp } from './shopping-queue.ts'

class Refused extends Error {}

function fakeIO(saved: QueuedOp[] = []) {
  const io = {
    saved: [...saved] as QueuedOp[],
    sent: [] as QueuedOp[][],
    owner: true,
    storage: 'ok' as 'ok' | 'purged' | 'full',
    network: 'ok' as 'ok' | 'down' | 'refuses',
    load: async () => io.saved,
    save: async (ops: QueuedOp[]) => {
      if (io.storage === 'full') throw new DOMException('Quota exceeded', 'QuotaExceededError')
      if (io.storage === 'purged') return false
      io.saved = ops
      return true
    },
    ownerSignedIn: async () => io.owner,
    sync: async (ops: QueuedOp[]) => {
      if (io.network === 'down') throw new TypeError('Failed to fetch')
      if (io.network === 'refuses') throw new Refused('Bad batch')
      io.sent.push(ops)
      return { results: ops.map((op, i) => ({ ok: true, id: op.op === 'add' ? 100 + i : undefined, stale: op.op === 'delete' })) }
    },
    refused: (error: unknown) => error instanceof Refused,
  }
  return io satisfies OutboxIO
}

const update = (id: number, checked: boolean): QueuedOp => ({ op: 'update', id, patch: { checked }, client_ts: '2026-12-03T10:00:00Z' })

describe('Outbox', () => {
  it('loads what was saved and continues its temporary ids below it', async () => {
    const outbox = new Outbox(fakeIO([{ op: 'add', temp_id: -3, list_id: 1, food: 'Milk', client_ts: 't' }]))
    await outbox.ready
    assert.equal(outbox.ops.length, 1)
    assert.equal(outbox.nextTempId(), -4)
  })

  it('counts an edit as queued only once it is stored', async () => {
    for (const storage of ['full', 'purged'] as const) {
      const io = fakeIO()
      const outbox = new Outbox(io)
      let notified = 0
      outbox.subscribe(() => notified++)
      await outbox.ready
      io.storage = storage
      assert.equal(await outbox.push(update(1, true)), false)
      assert.deepEqual(outbox.ops, [])
      assert.equal(notified, 1)
    }
  })

  it('keeps edits made in quick succession, in order', async () => {
    const io = fakeIO()
    const outbox = new Outbox(io)
    await Promise.all([outbox.push(update(1, true)), outbox.push(update(2, true)), outbox.push(update(1, false))])
    assert.deepEqual(io.saved.map((op) => op.op === 'update' && [op.id, op.patch.checked]), [[1, false], [2, true]])
  })

  it('sends nothing unless the server confirms the owner is signed in', async () => {
    const io = fakeIO([update(1, true)])
    io.owner = false
    const outbox = new Outbox(io)
    assert.equal(await outbox.flush(), 'held')
    assert.deepEqual(io.sent, [])
    assert.equal(outbox.ops.length, 1)
  })

  it('keeps the queue while the network is down', async () => {
    const io = fakeIO([update(1, true)])
    io.network = 'down'
    const outbox = new Outbox(io)
    assert.equal(await outbox.flush(), 'held')
    assert.equal(io.saved.length, 1)
  })

  it('sends the queue once, remaps added items and counts stale edits', async () => {
    const io = fakeIO([{ op: 'add', temp_id: -1, list_id: 1, food: 'Milk', client_ts: 't' }, { op: 'delete', id: 5, client_ts: 't' }])
    const outbox = new Outbox(io)
    await outbox.ready
    const sending = outbox.flush()
    const again = outbox.flush()
    await outbox.push(update(-1, true))
    assert.deepEqual(await sending, { sent: 2, stale: 1 })
    assert.equal(await again, await sending)
    assert.equal(io.sent.length, 1)
    assert.deepEqual(io.saved, [{ ...update(100, true) }])
  })

  it('drops a batch the server refused', async () => {
    const io = fakeIO([update(1, true)])
    io.network = 'refuses'
    const outbox = new Outbox(io)
    const outcome = await outbox.flush()
    assert.ok(typeof outcome === 'object' && 'refused' in outcome)
    assert.deepEqual(io.saved, [])
  })
})
