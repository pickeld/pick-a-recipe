import { DETAIL, RECIPE, expect, test } from '../nav-pr2/fixtures.ts'
import { COOK_LABEL, COOK_PATH } from './shared.ts'

// Chromium hands an <a download> request to its download manager, past page.route: the
// server's filename and headers are checked in tests/test_cooklang_export.py.
test('the recipe menu downloads a Cooklang file next to the JSON export', async ({ page }) => {
  await page.goto(DETAIL)
  await expect(page.getByRole('heading', { name: RECIPE.name })).toBeVisible()
  await page.getByRole('button', { name: 'More actions' }).click()
  const items = await page.getByRole('menuitem').allTextContents()
  expect(items.indexOf(COOK_LABEL)).toBe(items.indexOf('Export JSON') + 1)

  const download = page.waitForEvent('download')
  await page.getByRole('menuitem', { name: COOK_LABEL }).click()
  expect(new URL((await download).url()).pathname).toBe(COOK_PATH)
  expect(await page.evaluate(() => window.__sent)).toEqual([])
})
