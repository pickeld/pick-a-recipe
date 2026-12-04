import { devices, type Page } from '@playwright/test'

import { NATIVE_REPLIES, expectProposal, sent, type Envelope } from '../fixtures.ts'
import { DETAIL, RECIPE, RECIPE_ID, callsTo, expect, test } from '../nav-pr2/fixtures.ts'

const appUa = (bridge: number) => `${devices['Pixel 7'].userAgent} PickARecipeApp/100 (android; bridge ${bridge})`
const payload = ({ data }: Envelope) => Object.fromEntries(Object.entries(data).filter(([key]) => key !== 'metadata'))
const payloads = async (page: Page, component: string, event: string) => (await sent(page, component, event)).map(payload)

async function openRecipe(page: Page): Promise<void> {
  await page.goto(DETAIL)
  await expect(page.getByRole('heading', { name: RECIPE.name })).toBeVisible()
}

async function chooseDelete(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'More actions' }).click()
  await page.getByRole('menuitem', { name: 'Delete' }).click()
}

/** Answers the page's latest request for `component.event`, as the app does once the user chooses. */
async function answer(page: Page, component: string, event: string, data: (request: Record<string, unknown>) => Record<string, unknown>) {
  await expect.poll(async () => (await sent(page, component, event)).length).toBeGreaterThan(0)
  const message = (await sent(page, component, event)).at(-1)!
  const reply = { id: message.id, component, event, data: data(payload(message)) }
  await page.evaluate((r) => window.__par?.receive(r), reply)
}

type WireItem = { id: string; label: string }
const itemId = (label: string) => (request: Record<string, unknown>) => ({ id: (request.items as WireItem[]).find((i) => i.label === label)?.id ?? null })

/** In the app's menu at bridge 2. */
async function chooseNativeDelete(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'More actions' }).click()
  await answer(page, 'menu', 'show', itemId('Delete'))
}

const DELETE_CONFIRM = {
  title: 'Delete this recipe?',
  message: `"${RECIPE.name}" will be removed from the library for everyone, including plans and shopping lists.`,
  confirmLabel: 'Delete',
  cancelLabel: 'Cancel',
  destructive: true,
}

test.describe('at bridge 2', () => {
  test.use({ userAgent: appUa(2) })

  test.describe('when the user confirms', () => {
    test.use({ nativeReplies: { ...NATIVE_REPLIES, 'alert.confirm': { confirmed: true } } })

    test('asks in the app dialog, deletes and plays a haptic', async ({ page, calls }) => {
      await openRecipe(page)
      // From bridge 2 the app pops the deleted recipe's screen; '/library' is where it lands with nothing below.
      await expectProposal(page, '/library', () => chooseNativeDelete(page), 'pop')
      expect(await payloads(page, 'alert', 'confirm')).toEqual([DELETE_CONFIRM])
      expect(callsTo(calls, 'DELETE', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(1)
      expect(await payloads(page, 'haptic', 'play')).toEqual([{ style: 'heavy' }])
      await expect(page.getByRole('alertdialog')).toHaveCount(0)
    })
  })

  test.describe('when the user dismisses', () => {
    test.use({ nativeReplies: { ...NATIVE_REPLIES, 'alert.confirm': { confirmed: false } } })

    test('keeps the recipe and shows no web dialog', async ({ page, calls }) => {
      await openRecipe(page)
      await chooseNativeDelete(page)
      await expect.poll(() => payloads(page, 'alert', 'confirm')).toHaveLength(1)
      await expect(page.getByRole('alertdialog')).toHaveCount(0)
      expect(callsTo(calls, 'DELETE', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(0)
      expect(await payloads(page, 'haptic', 'play')).toEqual([])
    })
  })

  test('shows the recipe menu in the app, with sections and no web menu', async ({ page, calls }) => {
    await openRecipe(page)
    const trigger = page.getByRole('button', { name: 'More actions' })
    // The menu is a native dialog; with aria-haspopup Android WebView makes the button a Spinner and TalkBack drops its name.
    await expect(trigger).not.toHaveAttribute('aria-haspopup')
    await expect(trigger).not.toHaveAttribute('aria-expanded')
    await trigger.click()
    await expect.poll(() => payloads(page, 'menu', 'show')).toEqual([{
      items: [
        { id: '0', label: 'Edit', section: 0 },
        { id: '1', label: 'Add photo', section: 0 },
        { id: '3', label: 'Copy share link', section: 1 },
        { id: '4', label: 'Revoke share link', section: 1 },
        { id: '5', label: 'Export JSON', section: 1 },
        { id: '6', label: 'Export as Cooklang (.cook)', section: 1 },
        { id: '8', label: 'Review with Sous Chef', section: 2 },
        { id: '9', label: 'Suggest tags', section: 2 },
        { id: '10', label: 'Translate to Hebrew', section: 2 },
        { id: '11', label: 'Link ingredients to steps', section: 2 },
        { id: '13', label: 'Delete', section: 3, destructive: true },
      ],
    }])
    await expect(page.getByRole('menu')).toHaveCount(0)
    await answer(page, 'menu', 'show', () => ({ id: null }))
    await expect(page.getByRole('menu')).toHaveCount(0)
    await trigger.click()
    // Edit is a modal route: the app presents it as a sheet, so the page proposes the visit.
    await expectProposal(page, `${DETAIL}/edit`, () => answer(page, 'menu', 'show', itemId('Edit')))
    await expect(page.getByRole('dialog')).toHaveCount(0)
    expect(callsTo(calls, 'DELETE', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(0)
  })

  test('picks the library sort in the app', async ({ page }) => {
    await page.goto('/library')
    // A combobox, as the web picker is, though the app shows the list.
    const sort = page.getByRole('combobox', { name: 'Sort' })
    await expect(sort).toHaveText('Newest')
    await expect(sort).toHaveAttribute('aria-expanded', 'false')
    await sort.click()
    await expect(sort).toHaveAttribute('aria-expanded', 'true')
    await answer(page, 'select', 'show', () => ({ value: 'name' }))
    await expect(sort).toHaveText('Name')
    await expect(page).toHaveURL(/[?&]sort=name\b/)
    const [request] = await payloads(page, 'select', 'show')
    expect(request).toMatchObject({ title: 'Sort', value: 'newest', options: expect.arrayContaining([{ value: 'name', label: 'Name' }]) })
    await expect(page.getByRole('listbox')).toHaveCount(0)
  })

  // With no stored choice the theme follows the system setting, so each case sets it.
  for (const appearance of ['dark', 'light'] as const) {
    test.describe(`with a ${appearance} system theme`, () => {
      test.use({ colorScheme: appearance })

      test('reports the theme to the app', async ({ page }) => {
        await openRecipe(page)
        await expect.poll(() => payloads(page, 'theme', 'set')).toEqual([{ appearance }])
      })
    })
  }
})

test.describe('at bridge 1', () => {
  test.use({ userAgent: appUa(1), nativeReplies: { ...NATIVE_REPLIES, 'alert.confirm': { confirmed: true } } })

  test('keeps the web dialog and sends no level 2 messages', async ({ page, calls }) => {
    await openRecipe(page)
    await chooseDelete(page)
    const dialog = page.getByRole('alertdialog')
    await expect(dialog.getByRole('heading', { name: DELETE_CONFIRM.title })).toBeVisible()
    await expectProposal(page, '/library', () => dialog.getByRole('button', { name: 'Delete' }).click())
    expect(callsTo(calls, 'DELETE', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(1)
    expect(await payloads(page, 'alert', 'confirm')).toEqual([])
    expect(await payloads(page, 'theme', 'set')).toEqual([])
  })
})

const MILK = {
  id: 1, list_id: 1, food: 'Milk', quantity: null, unit: '', aisle: 'dairy', checked: false, excluded: false, position: 0,
  note: '', sources: [], manual: true, updated_at: '2026-01-01T00:00:00Z',
}

test.describe('haptics', () => {
  test('play on a cook step change and a shopping check-off', async ({ page }) => {
    await page.goto(`${DETAIL}/cook?servings=4`)
    await expect(page.getByText('Simmer the tomatoes.')).toBeVisible()
    await page.getByRole('button', { name: 'Finish' }).click()
    await expect.poll(() => payloads(page, 'haptic', 'play')).toEqual([{ style: 'selection' }])

    await page.route('**/api/kitchen/shopping', (route) =>
      route.fulfill({ json: { list_id: 1, groups: [{ aisle: 'dairy', items: [MILK] }], checked: [], excluded: [], aisles: ['dairy'] } }))
    await page.goto('/shopping')
    // A click, not check(): without a sync fixture the item does not stay checked, and check() would click again.
    await page.getByRole('checkbox', { name: 'Milk' }).click()
    await expect.poll(() => payloads(page, 'haptic', 'play')).toEqual([{ style: 'light' }])
  })
})
