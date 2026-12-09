import type { Page } from '@playwright/test'

import { expect, recipe, test } from '../fixtures.ts'

const TOKEN = 'tok'

const MANUAL = {
  per_serving: { calories: 420 }, total: { calories: 1680 }, matched: 0, usable: 0, source: 'manual', servings: 4,
  coverage: null, breakdown: [],
}
const NO_SERVINGS = {
  per_serving: {}, total: { calories: 364 }, matched: 4, usable: 4, source: 'auto', servings: null, coverage: 0.9, breakdown: [],
}

async function share(page: Page, nutrition: unknown) {
  await page.route(/\/api\/public\/share\//, (route) => route.fulfill({ json: { ...recipe('r1'), nutrition } }))
  await page.goto(`/s/${TOKEN}`)
}

const TEXT = {
  en: { whole: 'Whole recipe', perServing: 'Per serving', manual: 'Entered by hand', hint: 'The number of servings is missing' },
  he: { whole: 'כל המתכון', perServing: 'למנה', manual: 'הוזן ידנית', hint: 'מספר המנות חסר' },
} as const

/** Shared page nutrition, in both languages; the browser and app-mode projects each call it. */
export function sharedNutritionCases() {
  for (const lang of ['en', 'he'] as const) {
    test.describe(lang, () => {
      test.use({ locale: lang === 'he' ? 'he-IL' : 'en-US' })
      const text = TEXT[lang]

      test('manual nutrition shows as entered on a shared recipe', async ({ page }) => {
        await share(page, MANUAL)
        await expect(page.getByText('420')).toBeVisible()
        await expect(page.getByText(text.manual)).toBeVisible()
        await expect(page.getByRole('button', { name: text.perServing })).toBeVisible()
      })

      test('unknown servings show whole-recipe values only', async ({ page }) => {
        await share(page, NO_SERVINGS)
        await expect(page.getByText('364')).toBeVisible()
        await expect(page.getByRole('button', { name: text.whole })).toBeVisible()
        await expect(page.getByRole('button', { name: text.perServing })).toHaveCount(0)
        await expect(page.getByText(text.hint)).toBeVisible()
      })
    })
  }
}
