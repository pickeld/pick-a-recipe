import type { Page } from '@playwright/test'

import { expect, open, test } from '../fixtures.ts'

/** Headings in the page a sighted user sees; the sr-only h1 is a 1px clipped box. */
const seenHeadings = (page: Page) =>
  page.evaluate(() =>
    [...document.querySelectorAll('main h1, main h2, main h3')]
      .filter((h) => { const r = h.getBoundingClientRect(); return r.width > 1 && r.height > 1 })
      .map((h) => h.textContent?.trim()),
  )

for (const [path, title] of [['/planner', 'Meal planner'], ['/library', 'Library']] as const) {
  test(`${path} leaves its title to the native title bar and keeps one h1 for screen readers`, async ({ page }) => {
    await open(page, path)
    const h1 = page.locator('h1')
    await expect(h1).toHaveCount(1)
    await expect(page.getByRole('heading', { level: 1, name: title })).toHaveClass(/sr-only/)
    expect(await seenHeadings(page)).not.toContain(title)
  })
}

test('the planner keeps the empty drag status out of the tree until focus is on the board', async ({ page }) => {
  await open(page, '/planner')
  // TalkBack spoke a bare "status" on load from dnd-kit's empty assertive region.
  await expect(page.getByRole('status')).toHaveCount(0)
  await page.getByRole('button', { name: /^Add a meal: Dinner,/ }).first().focus()
  await expect(page.getByRole('status')).toHaveCount(1)
  await page.getByRole('button', { name: 'Today' }).focus()
  await expect(page.getByRole('status')).toHaveCount(0)
})

test.describe('in Hebrew', () => {
  test.use({ locale: 'he-IL' })

  test('the Extract page and an uploaded video job speak Hebrew', async ({ page }) => {
    await page.route(/\/api\/jobs$/, (route) => route.fulfill({
      json: {
        jobs: [{
          id: 'j1', url: 'upload:0123456789abcdef', status: 'queued', video_title: null, progress: 0, current_stage: null,
          stage_message: null, queue_position: 1, error_message: null, created_at: '2026-12-04 10:00:00', updated_at: '2026-12-04 10:00:00',
        }],
      },
    }))
    await open(page, '/')
    await expect(page.locator('html')).toHaveAttribute('lang', 'he')
    await expect(page.getByPlaceholder('הדביקו כאן כתובת (TikTok, ‏YouTube, ‏Instagram או כל אתר מתכונים…)')).toBeVisible()
    await expect(page.getByRole('button', { name: 'חילוץ מתכון' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'משימות פעילות' })).toBeVisible()
    await expect(page.getByRole('link', { name: 'סרטון שהועלה' })).toBeVisible()
    await expect(page.getByText('בתור — מקום 1')).toBeVisible()
    await expect(page.getByText(/upload:/)).toHaveCount(0)
  })
})
