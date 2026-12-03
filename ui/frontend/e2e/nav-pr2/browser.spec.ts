import { openToastAction } from '../fixtures.ts'
import { DETAIL, RECIPE, RECIPE_ID, callsTo, expect, test } from './fixtures.ts'

test.beforeEach(async ({ page }) => {
  await page.goto(DETAIL)
  await expect(page.getByRole('heading', { name: RECIPE.name })).toBeVisible()
})

test.afterEach(async ({ page }) => {
  expect(await page.evaluate(() => window.__sent)).toEqual([])
})

test('enters cook mode with the chosen servings and exits back to the recipe', async ({ page, calls }) => {
  await page.getByRole('button', { name: 'More servings' }).click()
  await expect(page.getByRole('link', { name: 'Cook mode' })).toHaveAttribute('href', `${DETAIL}/cook?servings=5`)
  // The detail page refetches with ?servings=5 itself, so only count what cook mode asks for.
  const before = callsTo(calls, 'GET', `/api/kitchen/recipes/${RECIPE_ID}`).length
  await page.getByRole('link', { name: 'Cook mode' }).click()
  await expect(page).toHaveURL(`${DETAIL}/cook?servings=5`)
  await expect(page.getByText('Simmer the tomatoes.')).toBeVisible()
  const cook = callsTo(calls, 'GET', `/api/kitchen/recipes/${RECIPE_ID}`).slice(before).map((r) => new URL(r.url()).search)
  expect(cook.length).toBeGreaterThan(0)
  expect(new Set(cook)).toEqual(new Set(['?servings=5']))

  await page.getByRole('link', { name: 'Exit cook mode' }).click()
  await expect(page).toHaveURL(DETAIL)
  await expect(page.getByRole('heading', { name: RECIPE.name })).toBeVisible()
  await page.goBack()
  await expect(page).toHaveURL(`${DETAIL}/cook?servings=5`)
  await page.goBack()
  await expect(page).toHaveURL(DETAIL)
})

test('the shopping toast opens the shopping list', async ({ page }) => {
  await page.getByRole('button', { name: 'Add all to shopping list' }).click()
  await openToastAction(page, 'Added 2 items', 'Shopping list', 1)
  await expect(page).toHaveURL('/shopping')
  await expect(page.getByText('Nothing to buy')).toBeVisible()
})

test('recipe edit is a dialog over the recipe with its own URL; Escape goes back, Save saves', async ({ page, calls }) => {
  const openEditor = async () => {
    await page.getByRole('button', { name: 'More actions' }).click()
    await page.getByRole('menuitem', { name: 'Edit' }).click()
    // Until the menu has animated out, Escape would close it instead of the dialog.
    await expect(page.getByRole('menu')).toHaveCount(0)
  }
  const dialog = page.getByRole('dialog', { name: 'Edit recipe' })
  await openEditor()
  await expect(page).toHaveURL(`${DETAIL}/edit`)
  // The dialog hides the page from the accessibility tree, not from view.
  await expect(page.locator('h2', { hasText: RECIPE.name })).toBeVisible()
  await expect(page.locator('header h1')).toHaveText('Library')
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(DETAIL)

  await openEditor()
  await expect(dialog.getByLabel('Name', { exact: true })).toHaveValue(RECIPE.name)
  await dialog.getByLabel('Name', { exact: true }).fill('Tomato soup, roasted')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(DETAIL)
  const [patch] = callsTo(calls, 'PATCH', `/api/kitchen/recipes/${RECIPE_ID}`)
  expect(patch.postDataJSON()).toMatchObject({ name: 'Tomato soup, roasted', ingredients: ['6 tomatoes'], servings: 4 })
})

test('a modal route loaded directly is a page that leaves for the recipe', async ({ page }) => {
  await page.goto(`${DETAIL}/edit`)
  await expect(page.getByRole('heading', { name: 'Edit recipe', level: 2 })).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page).toHaveURL(DETAIL)
  await expect(page.getByRole('heading', { name: RECIPE.name })).toBeVisible()
})

test('a confirmed delete returns to the library', async ({ page, calls }) => {
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Delete' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click()
  await expect(page).toHaveURL('/library')
  expect(callsTo(calls, 'DELETE', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(1)
})
