import { expect, sent, test } from '../fixtures.ts'

const toggle = (page: import('@playwright/test').Page) => page.getByRole('button', { name: /^(Change language|החלפת שפה)$/ })

test('?lang=he starts in Hebrew and is kept as the saved choice', async ({ page }) => {
  await page.goto('/?lang=he')
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await expect(page.locator('html')).toHaveAttribute('lang', 'he')
  await expect(toggle(page)).toBeVisible()
  expect(await page.evaluate(() => localStorage.getItem('lang'))).toBe('he')
  await page.goto('/')
  await expect(page.locator('html')).toHaveAttribute('lang', 'he')
  expect(await sent(page, 'app', 'localeChanged')).toEqual([])
})

test('an invalid ?lang= is ignored, and ?lang= wins over the saved choice', async ({ page }) => {
  await page.goto('/?lang=fr')
  await expect(toggle(page)).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await toggle(page).click()
  await expect(page.locator('html')).toHaveAttribute('lang', 'he')
  await page.goto('/?lang=en')
  await expect(page.locator('html')).toHaveAttribute('dir', 'ltr')
  expect(await page.evaluate(() => localStorage.getItem('lang'))).toBe('en')
})
