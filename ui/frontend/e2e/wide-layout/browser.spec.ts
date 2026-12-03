import {
  COOK, PHONE, TABLET_LANDSCAPE, TABLET_PORTRAIT, cook, cookModeCases, expect, openRecipe, ingredientsCard, position, recipeStep, serveTwoSteps, stepsCard,
  test, where,
} from './shared.ts'

test.describe('recipe page', () => {
  test('a wide window sets the ingredients beside the steps', async ({ page }) => {
    await page.setViewportSize(TABLET_LANDSCAPE)
    await openRecipe(page)
    expect(await where(ingredientsCard(page), stepsCard(page))).toBe('left')
  })

  // At 800 px the sidebar takes its share, so the content area is too narrow for two columns.
  for (const [name, size] of [['a tablet-wide window beside the sidebar', TABLET_PORTRAIT], ['a phone', PHONE]] as const) {
    test(`${name} stacks the ingredients above the steps`, async ({ page }) => {
      await page.setViewportSize(size)
      await openRecipe(page)
      expect(await where(ingredientsCard(page), stepsCard(page))).toBe('above')
    })
  }

  test('reflows live when the window widens', async ({ page }) => {
    await page.setViewportSize(TABLET_PORTRAIT)
    await openRecipe(page)
    await page.setViewportSize(TABLET_LANDSCAPE)
    await expect.poll(() => where(ingredientsCard(page), stepsCard(page))).toBe('left')
  })

  // A printed page is wide and tall, but the list must print whole, not as a box that scrolls.
  test('printing does not pin or clip the ingredients', async ({ page }) => {
    await page.setViewportSize(TABLET_LANDSCAPE)
    await openRecipe(page)
    expect(await position(ingredientsCard(page))).toBe('sticky')
    expect(await ingredientsCard(page).evaluate((e) => getComputedStyle(e).maxHeight)).not.toBe('none')
    await page.emulateMedia({ media: 'print' })
    expect(await position(ingredientsCard(page))).toBe('static')
    expect(await ingredientsCard(page).evaluate((e) => getComputedStyle(e).maxHeight)).toBe('none')
  })

  test('in Hebrew the columns mirror', async ({ page }) => {
    await page.setViewportSize(TABLET_LANDSCAPE)
    await serveTwoSteps(page)
    await page.goto('/library/r1?lang=he')
    await expect(recipeStep(page)).toBeVisible()
    expect(await where(ingredientsCard(page), stepsCard(page))).toBe('right')
  })
})

cookModeCases()

test('cook mode in Hebrew puts the panel at the right of the step', async ({ page }) => {
  await page.setViewportSize(TABLET_LANDSCAPE)
  await serveTwoSteps(page)
  await page.goto(`${COOK}&lang=he`)
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  const { panel, sheetButton } = cook(page, 'מצרכים')
  await expect(panel).toBeVisible()
  expect(await where(panel, recipeStep(page))).toBe('right')
  await expect(sheetButton).toBeHidden()
})
