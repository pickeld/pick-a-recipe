import { expect, test } from './fixtures.ts'

test('the browser keeps the sidebar, the header and the PWA worker', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Pick-a-Recipe' })).toBeVisible()
  await expect(page.locator('[data-slot="sidebar"]').first()).toBeVisible()
  await expect(page.locator('[data-slot="sidebar-trigger"]')).toBeVisible()
  await expect(page.locator('a[href="/logout"]')).toBeVisible()
  await expect(page.locator('html')).not.toHaveClass(/native-app/)

  await expect.poll(() => page.evaluate(() => navigator.serviceWorker.controller?.state)).toBe('activated')
  expect(await page.evaluate(() => window.__sent)).toEqual([])
})
