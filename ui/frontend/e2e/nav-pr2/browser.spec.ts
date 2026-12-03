import type { Page } from '@playwright/test'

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
  // Cook mode shares the detail page's ?servings=5 query, so it can render from the cache before
  // its own refetch reaches the route handler: wait for that request instead of reading it at once.
  const cook = () => callsTo(calls, 'GET', `/api/kitchen/recipes/${RECIPE_ID}`).slice(before).map((r) => new URL(r.url()).search)
  await expect.poll(() => cook().length).toBeGreaterThan(0)
  expect(new Set(cook())).toEqual(new Set(['?servings=5']))

  // Exit goes back to the recipe below instead of pushing another copy of it.
  const entries = () => page.evaluate(() => history.length)
  const inCook = await entries()
  await page.getByRole('link', { name: 'Exit cook mode' }).click()
  await expect(page).toHaveURL(DETAIL)
  await expect(page.getByRole('heading', { name: RECIPE.name })).toBeVisible()
  expect(await entries()).toBe(inCook)
  await page.goForward()
  await expect(page).toHaveURL(`${DETAIL}/cook?servings=5`)
})

test('cook mode opened directly exits to the recipe in place of its own entry', async ({ page }) => {
  await page.goto(`${DETAIL}/cook`)
  await expect(page.getByText('Simmer the tomatoes.')).toBeVisible()
  const entries = await page.evaluate(() => history.length)
  await page.keyboard.press('Escape')
  await expect(page).toHaveURL(DETAIL)
  expect(await page.evaluate(() => history.length)).toBe(entries)
})

test("Escape on cook mode's ingredients closes only the sheet", async ({ page }) => {
  // Narrower than cook mode's wide layout, which shows the list beside the step instead of a sheet.
  await page.setViewportSize({ width: 800, height: 720 })
  await page.goto(`${DETAIL}/cook`)
  await page.getByRole('button', { name: 'Ingredients', exact: true }).click()
  const sheet = page.getByRole('dialog', { name: 'Ingredients' })
  await expect(sheet).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(sheet).toHaveCount(0)
  await expect(page).toHaveURL(`${DETAIL}/cook`)
  await expect(page.getByText('Simmer the tomatoes.')).toBeVisible()
})

test('the shopping toast opens the shopping list', async ({ page }) => {
  await page.getByRole('button', { name: 'Add all to shopping list' }).click()
  await openToastAction(page, 'Added 2 items', 'Shopping list', 1)
  await expect(page).toHaveURL('/shopping')
  await expect(page.getByText('Nothing to buy')).toBeVisible()
})

const editDialog = (page: Page) => page.getByRole('dialog', { name: 'Edit recipe' })

/** Opens the editor dialog from the More menu and waits until Escape would reach it. */
async function openEditor(page: Page) {
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Edit' }).click()
  // Until the menu has animated out, Escape would close it instead of the dialog.
  await expect(page.getByRole('menu')).toHaveCount(0)
  // The dialog loads lazily; before its form mounts, Escape reaches nothing.
  await expect(editDialog(page).getByLabel('Name', { exact: true })).toHaveValue(RECIPE.name)
}

test('recipe edit is a dialog over the recipe with its own URL; Escape goes back, Save saves', async ({ page, calls }) => {
  const dialog = editDialog(page)
  await openEditor(page)
  await expect(page).toHaveURL(`${DETAIL}/edit`)
  // The dialog hides the page from the accessibility tree, not from view.
  await expect(page.locator('h2', { hasText: RECIPE.name })).toBeVisible()
  await expect(page.locator('header h1')).toHaveText('Library')
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(DETAIL)

  await openEditor(page)
  await dialog.getByLabel('Name', { exact: true }).fill('Tomato soup, roasted')
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(DETAIL)
  const [patch] = callsTo(calls, 'PATCH', `/api/kitchen/recipes/${RECIPE_ID}`)
  expect(patch.postDataJSON()).toMatchObject({ name: 'Tomato soup, roasted', ingredients: ['6 tomatoes'], servings: 4 })
})

test('Escape during a pending save goes back once, and the save finishing stays on the recipe', async ({ page }) => {
  let release = () => {}
  const held = new Promise<void>((resolve) => { release = resolve })
  let saving = false
  await page.route(`**/api/kitchen/recipes/${RECIPE_ID}`, async (route) => {
    if (route.request().method() !== 'PATCH') return route.fallback()
    saving = true
    await held
    await route.fulfill({ json: RECIPE })
  })
  const dialog = editDialog(page)
  await openEditor(page)
  await dialog.getByRole('button', { name: 'Save' }).click()
  await expect.poll(() => saving).toBe(true)
  await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeDisabled()
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(DETAIL)

  release()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  // A second history.back() would pop asynchronously; give it the time it would take.
  await page.waitForTimeout(500)
  await expect(page).toHaveURL(DETAIL)
  await expect(page.getByRole('heading', { name: RECIPE.name })).toBeVisible()
})

test('add to plan is a dialog over the recipe that keeps the serving count and saves', async ({ page, calls }) => {
  await page.getByRole('link', { name: 'Add to plan' }).click()
  const dialog = page.getByRole('dialog', { name: 'Add to meal plan' })
  await expect(dialog).toBeVisible()
  await expect(page).toHaveURL(`${DETAIL}/plan?servings=4`)
  await expect(page.locator('h2', { hasText: RECIPE.name })).toBeVisible()
  await expect(dialog.getByLabel('Servings')).toHaveValue('4')
  await dialog.getByRole('button', { name: 'Add', exact: true }).click()
  await expect(dialog).toHaveCount(0)
  await expect(page).toHaveURL(DETAIL)
  const [entry] = callsTo(calls, 'POST', '/api/kitchen/plan')
  expect(entry.postDataJSON()).toMatchObject({ recipe_id: RECIPE_ID, slot: 'dinner', servings: 4 })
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
