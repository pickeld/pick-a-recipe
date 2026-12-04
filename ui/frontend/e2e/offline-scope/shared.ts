import type { Page } from '@playwright/test'

/**
 * Makes every read-write IndexedDB transaction throw, as a storage error or a closed connection does, until
 * `allowWrites()`. A gate, not a count: how many writes activation makes depends on timing, and a counted
 * failure could land on the test's own click instead.
 */
export async function failWrites(page: Page): Promise<{ allowWrites: () => Promise<void> }> {
  await page.addInitScript(() => {
    const w = window as unknown as { __failWrites: boolean }
    w.__failWrites = true
    const transaction = IDBDatabase.prototype.transaction
    IDBDatabase.prototype.transaction = function (this: IDBDatabase, ...args: Parameters<IDBDatabase['transaction']>) {
      if (args[1] === 'readwrite' && w.__failWrites) throw new DOMException('Simulated storage failure', 'UnknownError')
      return transaction.apply(this, args)
    }
  })
  return { allowWrites: () => page.evaluate(() => { (window as unknown as { __failWrites: boolean }).__failWrites = false }) }
}

/**
 * Makes /api/me unreachable until `reach()` is called. A gate, not a count: how many calls the page makes
 * before the test acts depends on timing (a 1-in-4 local flake), and the page must stay unconfirmed until then.
 */
export async function unreachableMe(page: Page): Promise<{ reach: () => void }> {
  let blocked = true
  await page.route(/\/api\/me$/, (route) => (blocked ? route.abort('connectionrefused') : route.fallback()))
  return { reach: () => { blocked = false } }
}
