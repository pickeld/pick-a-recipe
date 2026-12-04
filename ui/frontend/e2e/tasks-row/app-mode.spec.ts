import type { Page } from '@playwright/test'

import { expect, open, test } from '../fixtures.ts'

const STAMP = new Date(Date.now() - 5 * 60_000).toISOString()

/** A finished history row with a long target list and a long host: the two parts of the meta that compete. */
const done = {
  source_type: 'history', job_id: 'j1', id: 1, url: 'https://www.some-long-recipe-website-host.example.com/recipes/pasta',
  video_title: 'Pasta', recipe_name: 'Pasta', recipe_data: null, status: 'success', error_message: null,
  created_at: STAMP, updated_at: STAMP, can_manage: true, thumbnail_path: null, thumbnail_data: null,
  output_target: 'Library & Tandoor & Mealie', progress: null, current_stage: null, stage_message: null,
}

const job = (id: string, status: string, progress: number) => ({
  id, url: `https://example.com/${id}`, status, video_title: `Job ${id}`, progress, current_stage: null, stage_message: null,
  queue_position: null, error_message: null, created_at: STAMP, updated_at: STAMP,
})

async function openTasks(page: Page): Promise<void> {
  await page.route(/\/api\/tasks(\?|$)/, (route) => route.fulfill({
    json: { tasks: [job('c1', 'cancelled', 90), job('f1', 'failed', 100), job('r1', 'running', 40)], counts: {} },
  }))
  await page.route(/\/api\/recipes(\?|$)/, (route) => route.fulfill({ json: { items: [done], total: 1, limit: 300, offset: 0 } }))
  await open(page, '/tasks')
}

/** The target wraps in full, with nothing clipped or overflowing, and the start of the host stays readable. */
async function expectReadable(page: Page, locale: string, width: number): Promise<void> {
  const target = page.getByTestId('task-row-target')
  await expect(target).toHaveCount(1)
  const text = (await target.textContent()) ?? ''
  expect(text.startsWith(locale === 'he-IL' ? '←' : '→')).toBe(true)
  expect(text).toContain('Mealie')
  const fits = await target.evaluate((el) => el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight)
  expect(fits, `target "${text}" is cut at ${width} px`).toBe(true)
  // The host truncates from its end in either language, so the start of the hostname is what shows.
  const host = page.getByTestId('task-row-host')
  await expect(host).toBeVisible()
  const shown = await host.evaluate((el) => ({ dir: getComputedStyle(el).direction, width: el.clientWidth }))
  expect(shown.dir).toBe('ltr')
  expect(shown.width, `host is hidden at ${width} px`).toBeGreaterThan(30)
}

for (const locale of ['en-US', 'he-IL']) {
  test.describe(`${locale} with large text`, () => {
    test.use({ locale, viewport: { width: 360, height: 800 } })

    test('the target still wraps in full at 130% text', async ({ page }) => {
      await page.addInitScript(() => {
        document.addEventListener('DOMContentLoaded', () => { document.documentElement.style.fontSize = '130%' })
      })
      await openTasks(page)
      expect(await page.evaluate(() => getComputedStyle(document.documentElement).fontSize)).toBe('20.8px')
      await expectReadable(page, locale, 360)
    })
  })

  for (const width of [320, 360, 412]) {
    test.describe(`${locale} at ${width} px`, () => {
      test.use({ locale, viewport: { width, height: 800 } })

      test('a done row shows its whole target and the start of its host', async ({ page }) => {
        await openTasks(page)
        await expectReadable(page, locale, width)
        // On a phone View is icon-only, still named for screen readers.
        await expect(page.getByRole('button', { name: locale === 'he-IL' ? 'הצגה' : 'View', exact: true })).toBeVisible()
      })

      test('a one-target row keeps the target on one line', async ({ page }) => {
        await page.route(/\/api\/tasks(\?|$)/, (route) => route.fulfill({ json: { tasks: [], counts: {} } }))
        await page.route(/\/api\/recipes(\?|$)/, (route) => route.fulfill({
          json: { items: [{ ...done, output_target: 'Tandoor' }], total: 1, limit: 300, offset: 0 },
        }))
        await open(page, '/tasks')
        const target = page.getByTestId('task-row-target')
        const lines = await target.evaluate((el) => Math.round(el.scrollHeight / parseFloat(getComputedStyle(el).lineHeight)))
        expect(lines).toBe(1)
        expect(await target.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true)
      })

      test('stopped jobs show no progress bar; a running one does', async ({ page }) => {
        await openTasks(page)
        await expect(page.getByRole('progressbar')).toHaveCount(1)
        await expect(page.getByText('90%')).toHaveCount(0)
        await expect(page.getByText('100%')).toHaveCount(0)
        await expect(page.getByText('40%')).toHaveCount(1)
      })
    })
  }
}
