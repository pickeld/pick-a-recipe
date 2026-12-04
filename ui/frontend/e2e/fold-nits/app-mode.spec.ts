import type { Page } from '@playwright/test'

import { RECIPE, RECIPE_ID } from '../nav-pr2/fixtures.ts'
import { DETAIL, expect, openCook, test } from '../wide-layout/shared.ts'

const PHONE_NARROW = { width: 360, height: 800 }
const FOLD_OPEN = { width: 852, height: 1000 }

const intersects = (a: { x: number; y: number; width: number; height: number }, b: typeof a) =>
  a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height

/** Two running timers, as the app reports them; the app owns timers in app mode. */
async function runTimers(page: Page): Promise<void> {
  const timers = [
    { id: 't1', label: 'Simmer the tomatoes', recipe: 'Tomato soup', endsAt: Date.now() + 600_000, duration: 600, done: false },
    { id: 't2', label: 'Rest the dough', recipe: 'Tomato soup', endsAt: Date.now() + 300_000, duration: 300, done: false },
  ]
  await page.evaluate((list) => window.__par?.emit('timersChanged', { timers: list, revision: 1 }), timers)
}

for (const [locale, previous, next] of [['en-US', 'Previous', 'Next'], ['he-IL', 'הקודם', 'הבא']] as const) {
  test.describe(`cook mode on a narrow phone (${locale})`, () => {
    test.use({ locale })

    test('a running timer never covers the Previous button', async ({ page }) => {
      await page.setViewportSize(PHONE_NARROW)
      await openCook(page)
      await page.getByRole('button', { name: next, exact: true }).click()
      await runTimers(page)
      const tray = page.locator('[data-timer-tray]')
      await expect(tray).toBeVisible()
      const prev = page.getByRole('button', { name: previous, exact: true })
      await expect(prev).toBeEnabled()
      const [a, b] = [await tray.boundingBox(), await prev.boundingBox()]
      if (!a || !b) throw new Error('not laid out')
      expect(intersects(a, b)).toBe(false)
      // Nor does it leave the screen: it sits above the step nav.
      expect(a.y + a.height).toBeLessThanOrEqual(b.y)
    })
  })
}

/** A recipe with every stat tile: total time, prep, servings and calories. */
async function serveAllStats(page: Page): Promise<void> {
  const recipe = {
    ...RECIPE,
    total_minutes: 95,
    prep_time: 'PT25M',
    nutrition: { per_serving: { calories: 412 }, total: { calories: 1648 }, matched: 1, usable: 1, source: 'auto', breakdown: [] },
  }
  await page.route(new RegExp(`/api/kitchen/recipes/${RECIPE_ID}(\\?|$)`), (route) =>
    route.request().method() === 'GET' ? route.fulfill({ json: recipe }) : route.fallback())
}

/** Labels and values of the stat tiles whose text is cut off. */
const truncated = (page: Page) => page.locator('[data-stat-tile] p').evaluateAll((ps) =>
  ps.filter((p) => p.scrollWidth > p.clientWidth).map((p) => p.textContent))

for (const locale of ['en-US', 'he-IL'] as const) {
  test.describe(`recipe stat tiles (${locale})`, () => {
    test.use({ locale })

    for (const width of [360, 412, 600, 852, 1280]) {
      test(`fit their labels at ${width} px wide`, async ({ page }) => {
        await page.setViewportSize(width === 852 ? FOLD_OPEN : { width, height: 900 })
        await serveAllStats(page)
        await page.goto(DETAIL)
        await expect(page.locator('[data-stat-tile]')).toHaveCount(4)
        expect(await truncated(page)).toEqual([])
      })
    }
  })
}
