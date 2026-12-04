import { NATIVE_REPLIES, expect, sent, test } from '../fixtures.ts'
import { VIDEO_ID, WATCH, declareComponents, stubTimedRecipe } from './shared.ts'

test.describe('an app without the browser component', () => {
  test('hides the step video, since the link could only be copied', async ({ page }) => {
    await declareComponents(page, ['page', 'toast', 'download', 'wakeLock', 'timers'])
    await stubTimedRecipe(page)
    await page.goto('/library/a')
    await expect(page.getByText('Fry the onion.')).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('data-bridge-components', /\btimers\b/)
    await expect(page.getByTestId('step-video')).toHaveCount(0)
    await page.goto('/library/a/cook')
    await expect(page.getByText('Fry the onion.')).toBeVisible()
    await expect(page.getByTestId('step-video')).toHaveCount(0)
  })
})

test.describe('an app that declares the browser component', () => {
  test.use({ nativeReplies: { ...NATIVE_REPLIES, 'browser.open': { ok: true } } })

  test('shows the step video and opens it through the app', async ({ page }) => {
    await declareComponents(page, ['page', 'toast', 'download', 'wakeLock', 'timers', 'browser'])
    await stubTimedRecipe(page, `https://www.youtube.com/shorts/${VIDEO_ID}`)
    await page.goto('/library/a/cook')
    const link = page.getByTestId('step-video')
    await expect(link).toHaveAttribute('href', WATCH)
    const url = page.url()
    await link.click()
    await expect.poll(async () => (await sent(page, 'browser', 'open')).map((m) => m.data.url)).toEqual([WATCH])
    expect(page.url()).toBe(url)
    expect(page.context().pages()).toHaveLength(1)
  })
})
