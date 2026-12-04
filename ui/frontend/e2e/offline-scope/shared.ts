import type { Page } from '@playwright/test'

/** Makes the first `count` read-write IndexedDB transactions throw, as a storage error or a closed connection does. */
export const failFirstWrites = (page: Page, count: number) => page.addInitScript((failures) => {
  let left = failures
  const transaction = IDBDatabase.prototype.transaction
  IDBDatabase.prototype.transaction = function (this: IDBDatabase, ...args: Parameters<IDBDatabase['transaction']>) {
    if (args[1] === 'readwrite' && left > 0) {
      left -= 1
      throw new DOMException('Simulated storage failure', 'UnknownError')
    }
    return transaction.apply(this, args)
  }
}, count)

/** Lets the first `count` requests to /api/me fail as if the server could not be reached. */
export async function unreachableMe(page: Page, count: number): Promise<void> {
  let left = count
  await page.route(/\/api\/me$/, (route) => {
    if (left <= 0) return route.fallback()
    left -= 1
    return route.abort('connectionrefused')
  })
}
