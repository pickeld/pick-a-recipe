import { expect, recipe, sent, test } from '../fixtures.ts'

test('the recipe page holds the screen awake through the app, as cook mode does', async ({ page }) => {
  await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: recipe('a') }))
  await page.goto('/library/a')
  await expect(page.getByRole('heading', { name: 'Recipe A' })).toBeVisible()
  await expect.poll(async () => (await sent(page, 'wakeLock', 'set')).map((m) => m.data.enabled)).toEqual([true])
})
