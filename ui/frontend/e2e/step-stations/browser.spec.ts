import type { Page } from '@playwright/test'

import { expect, recipe, test } from '../fixtures.ts'

/** An ingredient written for 4 and shown for 8: `shown` is the scaled amount, `quantity` the written one. */
const ingredient = (position: number, food: string, quantity: string, shown: string, unit: string, raw: string) => ({
  id: position + 1, position, section: '', food, quantity, unit, notes: '', raw, optional: false, scalable: true,
  amount: Number(shown), amount_max: null, display_quantity: shown, display_unit: unit,
})

const GOULASH = {
  ...recipe('a'),
  name: 'מרק גולאש עם קבנוס', language: 'he', servings: 8, base_servings: 4,
  ingredients: [
    ingredient(0, 'שמן זית', '2', '4', 'tbsp', '2 כפות שמן זית'),
    ingredient(1, 'בצלים קצוצים', '3', '6', '', '3 בצלים קצוצים'),
    ingredient(2, 'קבנוס', '1', '2', '', '1 קבנוס'),
  ],
  steps: [
    { position: 0, section: '', text: 'מחממים שמן זית בסיר גדול ומטגנים את הבצל עד להזהבה קלה.', timers: [], ingredient_refs: [0, 1] },
    { position: 1, section: '', text: 'מוסיפים 1000 גרם בשר ומבשלים.', timers: [], ingredient_refs: [] },
  ],
}

async function stub(page: Page) {
  await page.route(/\/api\/kitchen\/recipes\/a(\?.*)?$/, (route) => route.fulfill({ json: GOULASH }))
}

test('each step is a station on one line, listing its ingredients at the chosen amounts', async ({ page }) => {
  await stub(page)
  await page.goto('/library/a')
  const stations = page.getByTestId('step-station')
  await expect(stations).toHaveCount(2)
  const first = stations.first()
  await expect(first).toContainText('מחממים שמן זית בסיר גדול')
  const used = first.getByTestId('station-ingredients').getByRole('listitem')
  await expect(used).toHaveCount(2)
  await expect(used.nth(0)).toContainText('4')
  await expect(used.nth(0)).toContainText('שמן זית')
  await expect(used.nth(1)).toContainText('6')
  await expect(used.nth(1)).toContainText('בצלים קצוצים')
  // A step with no ingredient of its own shows none.
  await expect(stations.nth(1).getByTestId('station-ingredients')).toHaveCount(0)
  await expect(stations.nth(1)).toContainText('1000 גרם')
})

test('the stations stack down one vertical line, the numbers on the reading side', async ({ page }) => {
  await stub(page)
  await page.goto('/library/a')
  const stations = page.getByTestId('step-station')
  const [a, b] = [await stations.nth(0).boundingBox(), await stations.nth(1).boundingBox()]
  expect(a && b && b.y > a.y + a.height - 1).toBe(true)
  // Hebrew reads right to left: the number sits at the right edge of its station.
  const number = stations.nth(0).locator('span', { hasText: /^1$/ })
  const [n, s] = [await number.boundingBox(), await stations.nth(0).boundingBox()]
  expect(n && s && n.x + n.width > s.x + s.width - 4).toBe(true)
})
