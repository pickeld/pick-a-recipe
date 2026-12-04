import { expect, test } from '../fixtures.ts'
import { WATCH, stubTimedRecipe } from './shared.ts'

test('a YouTube recipe links each timed step to its second, in a new tab', async ({ page }) => {
  await stubTimedRecipe(page)
  await page.goto('/library/a')
  const links = page.getByTestId('step-video')
  await expect(links).toHaveCount(1)
  await expect(links).toHaveText('Watch this step in the video (1:05)')
  await expect(links).toHaveAttribute('href', WATCH)
  await expect(links).toHaveAttribute('target', '_blank')
  await expect(links).toHaveAttribute('rel', 'noopener noreferrer')
  await expect(page.getByRole('listitem').filter({ hasText: 'Fry the onion.' }).getByTestId('step-video')).toHaveCount(1)
})

test('cook mode offers the step video on the step that has a time', async ({ page }) => {
  await stubTimedRecipe(page)
  await page.goto('/library/a/cook')
  await expect(page.getByText('Fry the onion.')).toBeVisible()
  await expect(page.getByTestId('step-video')).toHaveAttribute('href', WATCH)
  await page.keyboard.press('ArrowRight')
  await expect(page.getByText('Serve.')).toBeVisible()
  await expect(page.getByTestId('step-video')).toHaveCount(0)
})

test('Hebrew labels the link in Hebrew', async ({ page }) => {
  await stubTimedRecipe(page)
  await page.goto('/library/a?lang=he')
  await expect(page.getByTestId('step-video')).toHaveText('לצפייה בשלב הזה בסרטון (1:05)')
})

for (const source of ['https://www.tiktok.com/@cook/video/7300000000000000000', 'https://www.instagram.com/reel/Cabc123/', '']) {
  test(`no step video for ${source || 'an uploaded video'}, the source link stays`, async ({ page }) => {
    await stubTimedRecipe(page, source)
    await page.goto('/library/a')
    await expect(page.getByText('Fry the onion.')).toBeVisible()
    await expect(page.getByTestId('step-video')).toHaveCount(0)
    if (source) await expect(page.locator(`a[href="${source}"]`)).toHaveCount(1)
  })
}
