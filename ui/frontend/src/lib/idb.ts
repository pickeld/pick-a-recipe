/** A tiny key-value store on IndexedDB, for data that must survive going offline. */

const DB_NAME = 'pick-a-recipe'
const STORE = 'kv'

let dbPromise: Promise<IDBDatabase> | null = null

function open(): Promise<IDBDatabase> {
  if (dbPromise) return dbPromise
  const opened: Promise<IDBDatabase> = new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1)
    req.onupgradeneeded = () => req.result.createObjectStore(STORE)
    req.onsuccess = () => {
      const db = req.result
      // The browser can close the connection later (storage cleared, the app suspended); the next call reopens.
      db.onclose = forget
      db.onversionchange = () => {
        forget()
        db.close()
      }
      resolve(db)
    }
    req.onerror = () => reject(req.error)
  })
  const forget = () => {
    if (dbPromise === opened) dbPromise = null
  }
  opened.catch(forget)
  dbPromise = opened
  return opened
}

/**
 * Starts a transaction and hands it to `run` in the same task. A cached connection the browser closed
 * under us (InvalidStateError) is dropped and the transaction starts once more on a fresh one.
 */
async function withTransaction<T>(mode: IDBTransactionMode, run: (tx: IDBTransaction) => Promise<T>): Promise<T> {
  const db = await open()
  let tx: IDBTransaction
  try {
    tx = db.transaction(STORE, mode)
  } catch (error) {
    if (!(error instanceof DOMException && error.name === 'InvalidStateError')) throw error
    if ((await dbPromise?.catch(() => null)) === db) dbPromise = null
    tx = (await open()).transaction(STORE, mode)
  }
  return run(tx)
}

export async function idbGet<T>(key: string): Promise<T | undefined> {
  try {
    return await withTransaction('readonly', (tx) => new Promise<T | undefined>((resolve, reject) => {
      const req = tx.objectStore(STORE).get(key)
      req.onsuccess = () => resolve(req.result as T | undefined)
      req.onerror = () => reject(req.error)
    }))
  } catch {
    return undefined
  }
}

/** Rejects when nothing was written: storage unavailable, or the quota is full. */
async function write(change: (store: IDBObjectStore) => void): Promise<void> {
  await withTransaction('readwrite', (tx) => new Promise<void>((resolve, reject) => {
    // Every failure ends in abort, including a quota error that fails no single request.
    tx.onabort = () => reject(tx.error ?? new DOMException('The write was aborted', 'AbortError'))
    tx.oncomplete = () => resolve()
    change(tx.objectStore(STORE))
  }))
}

export function idbSet(key: string, value: unknown): Promise<void> {
  return write((store) => store.put(value, key))
}

export function idbDel(key: string): Promise<void> {
  return write((store) => store.delete(key))
}

/**
 * Writes `value` only while `guard` still holds `expected`, and resolves to
 * whether it did. One transaction, so a purge from another tab cannot land
 * between the check and the write.
 */
export async function idbSetIf(key: string, value: unknown, guard: string, expected: unknown): Promise<boolean> {
  let written = false
  await write((store) => {
    const current = store.get(guard)
    current.onsuccess = () => {
      if (current.result !== expected) return
      store.put(value, key)
      written = true
    }
  })
  return written
}

/**
 * Appends the array at `from` to the array at `to` and deletes `from`, while
 * `guard` holds `expected`; resolves to whether it moved anything. One
 * transaction, so two tabs cannot both move it.
 */
export async function idbAdopt(from: string, to: string, guard: string, expected: unknown): Promise<boolean> {
  let moved = false
  await write((store) => {
    const check = store.get(guard)
    check.onsuccess = () => {
      if (check.result !== expected) return
      const source = store.get(from)
      source.onsuccess = () => {
        if (!Array.isArray(source.result)) return
        const target = store.get(to)
        target.onsuccess = () => {
          store.put([...(Array.isArray(target.result) ? target.result : []), ...source.result], to)
          store.delete(from)
          moved = true
        }
      }
    }
  })
  return moved
}

export type PurgeSet = { keys: string[]; prefixes: string[]; keep?: (key: string) => boolean }

/** Deletes every key in `keys` or under `prefixes` that `keep` does not claim, and sets `marker` to `token` if given, in one transaction. */
export function idbPurge({ keys, prefixes, keep }: PurgeSet, marker?: string, token?: string): Promise<void> {
  return write((store) => {
    keys.filter((key) => !keep?.(key)).forEach((key) => store.delete(key))
    for (const prefix of prefixes) {
      const cursor = store.openCursor(IDBKeyRange.bound(prefix, `${prefix}\uffff`))
      cursor.onsuccess = () => {
        const at = cursor.result
        if (!at) return
        if (!keep?.(String(at.key))) at.delete()
        at.continue()
      }
    }
    if (marker !== undefined) store.put(token, marker)
  })
}
