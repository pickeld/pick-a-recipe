import { expect, setVisibility, startVisibility, stubShopping, test } from '../fixtures.ts'
import { failWrites, unreachableMe } from './shared.ts'

test('a fresh user can edit the shopping list even when the first offline writes fail', async ({ page, context }) => {
  await stubShopping(context)
  // Every housekeeping write of the activation fails; the scope must activate anyway.
  const storage = await failWrites(page)
  await page.goto('/shopping')
  const item = page.getByLabel('Oat milk')
  await expect(item).toBeEnabled()
  await storage.allowWrites()
  await item.click()
  await expect(item).toBeChecked()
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
