import { useMemo, useSyncExternalStore } from 'react'
import { useOfflineScope, type ScopedStore } from '@/hooks/use-offline-scope'
import { ApiError } from '@/lib/api'
import { kitchen } from '@/lib/kitchen'
import { OUTBOX } from '@/lib/offline-cache'
import { Outbox } from '@/lib/shopping-outbox'
import type { QueuedOp } from '@/lib/shopping-queue'

// One per page, so the shopping page and sign-out never send the same queue twice.
let current: { store: ScopedStore; outbox: Outbox } | null = null

function outboxFor(store: ScopedStore): Outbox {
  if (current?.store !== store) {
    current = {
      store,
      outbox: new Outbox({
        load: () => store.read<QueuedOp[]>(OUTBOX),
        save: (ops) => store.write(OUTBOX, ops),
        ownerSignedIn: store.ownerSignedIn,
        sync: (ops) => kitchen.syncShopping(ops, store.user),
        // 409: the server saw another user's session. Keep the queue for its
        // owner rather than dropping it as a refused batch.
        refused: (error) => error instanceof ApiError && error.status !== 409,
      }),
    }
  }
  return current.outbox
}

/** The signed-in user's shopping outbox, or null until the server has said who that is. */
export function useShoppingOutbox(): Outbox | null {
  const { store } = useOfflineScope()
  return useMemo(() => (store ? outboxFor(store) : null), [store])
}

const NONE: QueuedOp[] = []
const nothing = () => () => {}

export function useOutboxOps(outbox: Outbox | null): QueuedOp[] {
  return useSyncExternalStore(outbox?.subscribe ?? nothing, outbox?.snapshot ?? (() => NONE))
}
