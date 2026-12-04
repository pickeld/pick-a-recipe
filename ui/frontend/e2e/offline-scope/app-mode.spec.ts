import { expect, stubShopping, test } from '../fixtures.ts'
import { unreachableMe } from './shared.ts'

test('the offline scope activates on appResumed after /api/me could not be reached', async ({ page, context }) => {
  await stubShopping(context)
  const me = await unreachableMe(page)
  await page.goto('/shopping')
  const item = page.getByLabel('Oat milk')
  await expect(item).toBeVisible()
  await expect(item).toBeDisabled()
  me.reach()
  await page.evaluate(() => window.__par?.emit('appResumed', {}))
  await expect(item).toBeEnabled()
})
