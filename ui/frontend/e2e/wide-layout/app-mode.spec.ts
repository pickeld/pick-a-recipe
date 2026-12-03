import {
  PHONE, PHONE_LANDSCAPE, TABLET_LANDSCAPE, TABLET_PORTRAIT, cook, cookModeCases, expect, ingredientsCard, openCook, openRecipe, position,
  recipeStep, stepsCard, test, where,
} from './shared.ts'

test.describe('recipe page', () => {
  // No sidebar in the app: a tablet in portrait has room for both columns.
  for (const [name, size] of [['a tablet in landscape', TABLET_LANDSCAPE], ['a tablet in portrait', TABLET_PORTRAIT]] as const) {
    test(`${name} sets the ingredients beside the steps, kept in view while the steps scroll`, async ({ page }) => {
      await page.setViewportSize(size)
      await openRecipe(page)
      expect(await where(ingredientsCard(page), stepsCard(page))).toBe('left')
      expect(await position(ingredientsCard(page))).toBe('sticky')
    })
  }

  // Too short for a list that scrolls on its own: two columns that scroll with the page.
  test('a phone in landscape sets the columns side by side without pinning the list', async ({ page }) => {
    await page.setViewportSize(PHONE_LANDSCAPE)
    await openRecipe(page)
    expect(await where(ingredientsCard(page), stepsCard(page))).toBe('left')
    expect(await position(ingredientsCard(page))).toBe('static')
  })

  test('a phone stacks the ingredients above the steps', async ({ page }) => {
    await page.setViewportSize(PHONE)
    await openRecipe(page)
    expect(await where(ingredientsCard(page), stepsCard(page))).toBe('above')
    expect(await position(ingredientsCard(page))).toBe('static')
  })

  test('unfolding reflows live', async ({ page }) => {
    await page.setViewportSize(PHONE)
    await openRecipe(page)
    await page.setViewportSize(TABLET_PORTRAIT)
    await expect.poll(() => where(ingredientsCard(page), stepsCard(page))).toBe('left')
  })
})

cookModeCases()

test.describe('in Hebrew, from the WebView locale', () => {
  test.use({ locale: 'he-IL' })

  test('the recipe page mirrors its columns', async ({ page }) => {
    await page.setViewportSize(TABLET_LANDSCAPE)
    await openRecipe(page)
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
    expect(await where(ingredientsCard(page), stepsCard(page))).toBe('right')
  })

  test('cook mode puts the panel at the right of the step', async ({ page }) => {
    await page.setViewportSize(TABLET_LANDSCAPE)
    await openCook(page)
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
    const { panel, sheetButton } = cook(page, 'מצרכים')
    await expect(panel).toBeVisible()
    expect(await where(panel, recipeStep(page))).toBe('right')
    await expect(sheetButton).toBeHidden()
  })
})
