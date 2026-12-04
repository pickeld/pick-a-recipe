import { expect, setVisibility, startVisibility, stubShopping, test } from '../fixtures.ts'
import { failFirstWrites, unreachableMe } from './shared.ts'

test('a fresh user can edit the shopping list even when the first offline writes fail', async ({ page, context }) => {
  await stubShopping(context)
  // The housekeeping of the first activation (legacy queue, legacy payloads), and its retry.
  await failFirstWrites(page, 4)
  await page.goto('/shopping')
  const item = page.getByLabel('Oat milk')
  await expect(item).toBeEnabled()
  await item.click()
  await expect(item).toBeChecked()
})

test('the offline scope activates once the page is back on screen after /api/me failed', async ({ page, context }) => {
  await stubShopping(context)
  await startVisibility(page, 'visible')
  await unreachableMe(page, 2)
  await page.goto('/shopping')
  const item = page.getByLabel('Oat milk')
  await expect(item).toBeVisible()
  await expect(item).toBeDisabled()
  await setVisibility(page, 'hidden')
  await setVisibility(page, 'visible')
  await expect(item).toBeEnabled()
})
