import { expect, test } from '../fixtures.ts'

test('the first screen of a page load keeps focus on the document', async ({ page }) => {
  await page.goto('/settings')
  await expect(page.getByRole('heading', { level: 2, name: 'Settings' })).toBeVisible()
  // Longer than route focus waits for a heading, so a late focus would show.
  await page.waitForTimeout(800)
  expect(await page.evaluate(() => document.activeElement === document.body)).toBe(true)
  await expect(page.locator('#route-announcer')).toHaveText('')
})

test('the Sous Chef button comes after the screen in reading order', async ({ page }) => {
  await page.goto('/settings')
  const bubble = page.getByRole('button', { name: 'Ask Sous Chef' })
  await expect(bubble).toBeVisible()
  const after = await page.evaluate(() => {
    const main = document.querySelector('main')
    const button = document.querySelector('button[aria-label="Ask Sous Chef"]')
    return !!main && !!button && Boolean(main.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING) && !main.contains(button)
  })
  expect(after).toBe(true)
})
