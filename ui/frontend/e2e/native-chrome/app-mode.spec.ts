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
      await expectProposal(page, '/library', () => chooseDelete(page))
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
      await chooseDelete(page)
      await expect.poll(() => payloads(page, 'alert', 'confirm')).toHaveLength(1)
      await expect(page.getByRole('alertdialog')).toHaveCount(0)
      expect(callsTo(calls, 'DELETE', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(0)
      expect(await payloads(page, 'haptic', 'play')).toEqual([])
    })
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
