import type { Locator, Page } from '@playwright/test'

import { DETAIL, RECIPE, RECIPE_ID, expect, test } from '../nav-pr2/fixtures.ts'

export { DETAIL, expect, test }

export const COOK = `${DETAIL}/cook?servings=4`

// Window sizes in CSS px: a tablet both ways, a phone both ways.
export const TABLET_LANDSCAPE = { width: 1280, height: 800 }
export const TABLET_PORTRAIT = { width: 800, height: 1280 }
export const PHONE = { width: 412, height: 915 }
export const PHONE_LANDSCAPE = { width: 915, height: 412 }

const ingredient = (position: number, food: string, quantity: string) => ({
  ...RECIPE.ingredients[0], id: position + 1, position, food, quantity, raw: `${quantity} ${food}`, display_quantity: quantity,
})

/** Two steps that use different ingredients, so the highlighted one moves with the step. */
const TWO_STEPS = {
  ...RECIPE,
  ingredients: [ingredient(0, 'tomatoes', '6'), ingredient(1, 'onion', '1')],
  steps: [
    { position: 0, section: '', text: 'Chop the onion.', timers: [], ingredient_refs: [1] },
    { ...RECIPE.steps[0], position: 1, text: 'Simmer the tomatoes.', ingredient_refs: [0] },
  ],
}

/** Page routes run before the context's, so the recipe GETs get the two-step recipe and the rest falls through. */
export async function serveTwoSteps(page: Page): Promise<void> {
  await page.route(new RegExp(`/api/kitchen/recipes/${RECIPE_ID}(\\?|$)`), (route) =>
    route.request().method() === 'GET' ? route.fulfill({ json: TWO_STEPS }) : route.fallback())
}

type Where = 'left' | 'right' | 'above' | 'below'

/** Where `a` sits relative to `b` on screen. */
export async function where(a: Locator, b: Locator): Promise<Where> {
  const [p, q] = [await a.boundingBox(), await b.boundingBox()]
  if (!p || !q) throw new Error('not laid out')
  if (p.x + p.width <= q.x) return 'left'
  if (p.x >= q.x + q.width) return 'right'
  return p.y + p.height <= q.y ? 'above' : 'below'
}

export const recipeStep = (page: Page) => page.getByText('Chop the onion.')
const card = (page: Page, inner: Locator) => page.locator('[data-slot="card"]').filter({ has: inner })
/** The recipe page's ingredients and steps cards. */
export const ingredientsCard = (page: Page) => card(page, page.getByRole('checkbox', { name: '6 tomatoes' }))
export const stepsCard = (page: Page) => card(page, recipeStep(page))
export const position = (l: Locator) => l.evaluate((e) => getComputedStyle(e).position)

/** Cook mode's panel beside the step, the button that opens the sheet, and the sheet itself. */
export const cook = (page: Page, ingredients = 'Ingredients') => ({
  panel: page.getByRole('complementary', { name: ingredients }),
  sheetButton: page.getByRole('button', { name: ingredients }),
  sheet: page.getByRole('dialog', { name: ingredients }),
})

export async function openCook(page: Page): Promise<void> {
  await serveTwoSteps(page)
  await page.goto(COOK)
  await expect(recipeStep(page)).toBeVisible()
}

export async function openRecipe(page: Page, path = DETAIL): Promise<void> {
  await serveTwoSteps(page)
  await page.goto(path)
  await expect(recipeStep(page)).toBeVisible()
}

/** The cook-mode cases both projects share: everything but the locale and the recipe page's narrow widths. */
export function cookModeCases(): void {
  test.describe('cook mode', () => {
    test('a tablet in landscape shows the whole list beside the step, following it, and no sheet button', async ({ page }) => {
      await page.setViewportSize(TABLET_LANDSCAPE)
      await openCook(page)
      const { panel, sheetButton } = cook(page)
      await expect(panel).toBeVisible()
      expect(await where(panel, recipeStep(page))).toBe('left')
      await expect(sheetButton).toBeHidden()
      // The panel highlights the step's ingredients in place of the "For this step" box.
      await expect(page.getByText('For this step')).toBeHidden()
      const highlighted = panel.locator('[data-highlight]')
      await expect(highlighted).toHaveText('1 onion')

      // Space on a focused checkbox in the panel ticks it and stays on the step; arrows still turn the page.
      await panel.getByRole('checkbox', { name: '6 tomatoes' }).focus()
      await page.keyboard.press(' ')
      await expect(panel.getByRole('checkbox', { name: '6 tomatoes' })).toBeChecked()
      await expect(page.getByText('Step 1 of 2')).toBeVisible()
      await page.keyboard.press('ArrowRight')
      await expect(page.getByText('Step 2 of 2')).toBeVisible()
      await expect(highlighted).toHaveText('6 tomatoes')
      // The step's timer stays with the step.
      await expect(page.getByRole('main').getByRole('button', { name: /10/ })).toBeVisible()
    })

    for (const [name, size] of [['a tablet in portrait', TABLET_PORTRAIT], ['a phone in landscape', PHONE_LANDSCAPE], ['a phone', PHONE]] as const) {
      test(`${name} keeps one column and the ingredients sheet`, async ({ page }) => {
        await page.setViewportSize(size)
        await openCook(page)
        const { panel, sheetButton, sheet } = cook(page)
        await expect(panel).toBeHidden()
        await expect(page.getByText('For this step')).toBeVisible()
        await sheetButton.click()
        await expect(sheet.getByRole('checkbox', { name: '1 onion' })).toBeVisible()
      })
    }

    test('widening the window reflows live: an open sheet gives way to the panel, and narrowing brings the sheet back', async ({ page }) => {
      await page.setViewportSize(TABLET_PORTRAIT)
      await openCook(page)
      const { panel, sheetButton, sheet } = cook(page)
      await sheetButton.click()
      await sheet.getByRole('checkbox', { name: '1 onion' }).check()

      await page.setViewportSize(TABLET_LANDSCAPE)
      await expect(sheet).toBeHidden()
      await expect(panel).toBeVisible()
      // One list behind both: what was ticked in the sheet is ticked beside the step.
      await expect(panel.getByRole('checkbox', { name: '1 onion' })).toBeChecked()

      await page.setViewportSize(TABLET_PORTRAIT)
      await expect(panel).toBeHidden()
      await sheetButton.click()
      await expect(sheet.getByRole('checkbox', { name: '1 onion' })).toBeChecked()
    })
  })
}
