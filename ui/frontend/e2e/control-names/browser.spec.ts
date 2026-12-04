import { DETAIL, RECIPE, expect, test } from '../nav-pr2/fixtures.ts'

test('recipe sections are h3 under the recipe name, and the favourite heart is a switch', async ({ page }) => {
  await page.goto(DETAIL)
  await expect(page.getByRole('heading', { level: 2, name: RECIPE.name })).toBeVisible()
  for (const name of ['Ingredients', 'Steps', 'Nutrition']) await expect(page.getByRole('heading', { level: 3, name, exact: true })).toBeVisible()
  await expect(page.getByRole('switch', { name: 'Favorite', exact: true })).toHaveAttribute('aria-checked', 'false')
  await expect(page.getByRole('button', { name: 'More actions' })).toHaveAttribute('aria-haspopup', 'menu')
})

test('fields labelled by a placeholder get a real name', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('textbox', { name: 'Recipe link' })).toBeVisible()
  await page.goto('/shopping')
  await expect(page.getByRole('textbox', { name: 'Add an item' })).toBeVisible()
  await page.goto('/tasks')
  await expect(page.getByRole('textbox', { name: 'Search tasks' })).toBeVisible()
})

test('task filters are a radio group: one tab stop, arrows move the selection', async ({ page }) => {
  await page.goto('/tasks')
  const group = page.getByRole('radiogroup', { name: 'Show tasks' })
  const all = group.getByRole('radio', { name: 'All' })
  await expect(all).toHaveAttribute('aria-checked', 'true')
  await expect(group.locator('[tabindex="0"]')).toHaveCount(1)
  await all.focus()
  await page.keyboard.press('ArrowRight')
  const approval = group.getByRole('radio', { name: 'Needs approval' })
  await expect(approval).toBeFocused()
  await expect(approval).toHaveAttribute('aria-checked', 'true')
  await expect(all).toHaveAttribute('aria-checked', 'false')
  await page.keyboard.press('End')
  await expect(group.getByRole('radio', { name: 'Cancelled' })).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await expect(all).toBeFocused()
  await group.getByRole('radio', { name: 'Done' }).click()
  await expect(group.getByRole('radio', { name: 'Done' })).toHaveAttribute('aria-checked', 'true')
})

test('dismissing the last web timer leaves focus on the page, not the body', async ({ page }) => {
  await page.goto(`${DETAIL}/cook?servings=4`)
  await expect(page).toHaveTitle('Cook mode · Pick-a-Recipe')
  await page.getByTitle('Start timer').click()
  const tray = page.locator('[data-timer-tray]')
  await expect(tray.getByText('10 minutes left')).toBeAttached()
  await tray.getByRole('button', { name: 'Dismiss' }).click()
  await expect(tray).toHaveCount(0)
  // Cook mode's h1 sits in its header, outside <main>; focus goes there, never to <main> itself.
  expect(await page.evaluate(() => document.activeElement?.tagName)).toBe('H1')
})
