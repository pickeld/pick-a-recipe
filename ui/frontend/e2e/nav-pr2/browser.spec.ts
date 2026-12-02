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

test('a confirmed delete returns to the library', async ({ page, calls }) => {
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Delete' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click()
  await expect(page).toHaveURL('/library')
  expect(callsTo(calls, 'DELETE', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(1)
})
