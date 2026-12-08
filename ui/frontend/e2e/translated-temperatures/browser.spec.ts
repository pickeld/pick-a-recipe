import type { Page, Request } from '@playwright/test'

import { expect, test } from '../fixtures.ts'
import { RECIPE, RECIPE_ID } from '../nav-pr2/fixtures.ts'

const DETAIL = `/library/${RECIPE_ID}`
const STEP = { original: 'Bake at 350°F.', metric: 'Bake at 175°C.' }
const HEBREW_STEP = { original: 'לאפות ב-350°F.', metric: 'לאפות ב-175°C.' }
type Shown = keyof typeof STEP

const unitsOf = (request: Request): Shown => (new URL(request.url()).searchParams.get('units') === 'metric' ? 'metric' : 'original')

const hebrew = (units: Shown) => ({
  lang: 'he', dir: 'rtl', stale: false, updated_at: '2026-01-02T00:00:00Z', name: 'מרק עגבניות', description: '',
  ingredients: [{ food: 'עגבניות', notes: '', section: '' }],
  steps: [{ text: HEBREW_STEP[units], section: '' }],
})

/**
 * Recipe r1 in the units it is asked for, with a stored Hebrew translation once `translated()` says so.
 * `gate`, when given, holds the metric translation until it resolves. Returns the translation reads.
 */
async function stubRecipe(page: Page, translated: () => boolean, gate?: Promise<void>): Promise<Request[]> {
  const reads: Request[] = []
  await page.route(/\/api\/kitchen\/collections$/, (route) => route.fulfill({ json: { collections: [] } }))
  await page.route(new RegExp(`/api/kitchen/recipes/${RECIPE_ID}(\\?.*)?$`), (route) => {
    const units = unitsOf(route.request())
    return route.fulfill({
      json: {
        ...RECIPE, units,
        steps: [{ position: 0, section: '', text: STEP[units], timers: [], ingredient_refs: [], start_s: null }],
        translations: translated() ? [{ lang: 'he', stale: false, updated_at: '2026-01-02T00:00:00Z' }] : [],
      },
    })
  })
  await page.route(new RegExp(`/api/kitchen/recipes/${RECIPE_ID}/translations/he(\\?.*)?$`), async (route) => {
    reads.push(route.request())
    const units = unitsOf(route.request())
    if (gate && units === 'metric') await gate
    await route.fulfill({ json: hebrew(units) })
  })
  return reads
}

test('switching units keeps the active translation and updates its temperatures', async ({ page }) => {
  let release = () => {}
  const gate = new Promise<void>((resolve) => { release = resolve })
  const reads = await stubRecipe(page, () => true, gate)
  await page.goto(DETAIL)
  await page.getByRole('group', { name: 'Recipe language' }).getByRole('button', { name: 'Hebrew' }).click()
  await expect(page.getByText(HEBREW_STEP.original)).toBeVisible()

  await page.getByRole('radio', { name: 'Metric' }).click()
  await expect.poll(() => reads.map(unitsOf)).toEqual(['original', 'metric'])
  // While the converted copy loads, the Hebrew words stay on screen rather than the English recipe.
  await expect(page.getByText(HEBREW_STEP.original)).toBeVisible()
  await expect(page.getByText(STEP.metric)).toHaveCount(0)
  release()
  await expect(page.getByText(HEBREW_STEP.metric)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Hebrew' })).toHaveAttribute('aria-pressed', 'true')

  await page.getByRole('radio', { name: 'Original' }).click()
  await expect(page.getByText(HEBREW_STEP.original)).toBeVisible()
})

test('a new translation shows the copy in the units on screen, not the POST answer', async ({ page }) => {
  let translated = false
  const reads = await stubRecipe(page, () => translated)
  await page.route(new RegExp(`/api/kitchen/recipes/${RECIPE_ID}/translations$`), (route) => {
    translated = true
    return route.fulfill({ json: hebrew('original') })
  })
  await page.goto(DETAIL)
  await page.getByRole('radio', { name: 'Metric' }).click()
  await expect(page.getByText(STEP.metric)).toBeVisible()
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Translate to Hebrew' }).click()
  await expect(page.getByText(HEBREW_STEP.metric)).toBeVisible()
  await expect(page.getByText(HEBREW_STEP.original)).toHaveCount(0)
  expect(reads.map(unitsOf)).toEqual(['metric'])
})
