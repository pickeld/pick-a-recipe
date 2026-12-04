import { expect, test } from '../fixtures.ts'
import { stubEvents } from './shared.ts'

test('creates an event from a preset, with its name and note', async ({ page }) => {
  const calls = await stubEvents(page)
  await page.goto('/events')
  await expect(page.getByText('Pesach seder')).toBeVisible()
  await page.getByRole('button', { name: 'New event' }).click()
  const dialog = page.getByRole('dialog', { name: 'New event menu' })
  await dialog.getByRole('combobox', { name: 'Start from' }).click()
  await page.getByRole('option', { name: 'Pesach seder' }).click()
  await expect(dialog.getByLabel('Name')).toHaveValue('Pesach seder')
  await expect(dialog.getByTestId('preset-note')).toContainText('Check chametz')
  await dialog.getByLabel('Date').fill('2027-04-21')
  await dialog.getByLabel('Guests').fill('12')
  await dialog.getByRole('button', { name: 'Create' }).click()
  await expect(page).toHaveURL(/\/events\/1$/)
  expect(calls[0]).toEqual({
    method: 'POST', path: '/api/kitchen/events',
    body: { name: 'Pesach seder', date: '2027-04-21', guests: 12, preset: 'pesach_seder', lang: 'en' },
  })
})

test('the menu groups dishes by course and warns on meat with dairy, unknown named apart', async ({ page }) => {
  await stubEvents(page)
  await page.goto('/events/1')
  await expect(page.getByRole('heading', { name: 'Pesach seder' })).toBeVisible()
  await expect(page.getByTestId('course-dessert').getByTestId('event-dish')).toHaveCount(2)
  await expect(page.getByTestId('course-fish')).toContainText('No dish yet')
  const notices = page.getByTestId('kosher-notices')
  await expect(notices).toContainText('Meat and dairy dishes on the same menu')
  await expect(notices).toContainText('1 dish has an unknown kosher category and was not checked.')
  await expect(page.getByTestId('course-main')).toContainText('Meat (suggested)')
  await expect(page.getByTestId('preset-note')).toContainText('Check chametz')
})

test('the guest stepper rescales the menu, and the menu goes to the shopping list', async ({ page }) => {
  const calls = await stubEvents(page)
  await page.goto('/events/1')
  const soup = page.getByTestId('course-soup')
  await soup.getByText('Ingredients').click()
  await expect(soup).toContainText('400 g lentils')
  await page.getByRole('button', { name: 'More guests' }).click()
  await expect(page.getByRole('group', { name: 'Guests' }).getByRole('spinbutton')).toHaveValue('9')
  await expect(soup).toContainText('450 g lentils')
  await page.getByRole('button', { name: 'Add to shopping list' }).click()
  await expect(page.getByText('Added 5 items from the menu')).toBeVisible()
  expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual(['PATCH /api/kitchen/events/1', 'POST /api/kitchen/events/1/shopping'])
  expect(calls[0].body).toEqual({ guests: 9 })
})

test('Hebrew shows the event in Hebrew', async ({ page }) => {
  await stubEvents(page)
  await page.goto('/events/1?lang=he')
  await expect(page.getByTestId('kosher-notices')).toContainText('מנות בשריות וחלביות באותו תפריט')
  await expect(page.getByTestId('preset-note')).toContainText('בדיקת חמץ')
  await expect(page.getByTestId('course-dessert')).toContainText('קינוח')
})

test('the planner links to the event menus', async ({ page }) => {
  await stubEvents(page)
  await page.goto('/planner')
  await page.getByRole('main').getByRole('link', { name: 'Event menus' }).click()
  await expect(page).toHaveURL(/\/events$/)
  await expect(page.getByRole('heading', { level: 2, name: 'Event menus' })).toBeVisible()
})
