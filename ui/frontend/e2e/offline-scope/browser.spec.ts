import { expect, setVisibility, startVisibility, stubShopping, test } from '../fixtures.ts'
import { DETAIL } from '../nav-pr2/fixtures.ts'
import { stubUnits } from '../recipe-units/shared.ts'
import { failWrites, unreachableMe } from './shared.ts'

test('a fresh user can edit the shopping list even when the first offline writes fail', async ({ page, context }) => {
  // The stub server never stores a tick, so a synced tick is refetched unchecked: hold the sync until the
  // tick has been seen queued, then check that it reached the server.
  let server: 'ok' | 'unreachable' = 'unreachable'
  const synced = await stubShopping(context, () => server)
  // Every housekeeping write of the activation fails; the scope must activate anyway.
  const storage = await failWrites(page)
  await page.goto('/shopping')
  const item = page.getByLabel('Oat milk')
  await expect(item).toBeEnabled()
  await storage.allowWrites()
  await item.click()
  await expect(item).toBeChecked()
  await expect(page.getByText('1 pending')).toBeVisible()
  server = 'ok'
  await page.evaluate(() => dispatchEvent(new Event('online')))
  await expect.poll(() => synced).toEqual([[expect.objectContaining({ op: 'update', id: 1, patch: { checked: true } })]])
})

test('the offline scope activates once the page is back on screen after /api/me failed', async ({ page, context }) => {
  await stubShopping(context)
  await startVisibility(page, 'visible')
  const me = await unreachableMe(page)
  await page.goto('/shopping')
  const item = page.getByLabel('Oat milk')
  await expect(item).toBeVisible()
  await expect(item).toBeDisabled()
  me.reach()
  await setVisibility(page, 'hidden')
  await setVisibility(page, 'visible')
  await expect(item).toBeEnabled()
})

test('offline reopen keeps the last confirmed units', async ({ page }) => {
  await stubUnits(page, { account: 'metric', patches: [] })
  await page.goto(DETAIL)
  await expect(page.getByText('Units: metric')).toBeVisible()
  // /api/me is now unreachable: the page falls back to the default it last confirmed for this user.
  await page.route(/\/api\/me$/, (route) => route.abort('connectionrefused'))
  await page.reload()
  await expect(page.getByText('Units: metric')).toBeVisible()
})
