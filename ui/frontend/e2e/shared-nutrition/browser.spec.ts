import { expect, recipe, test } from '../fixtures.ts'
import { sharedNutritionCases } from './shared.ts'

sharedNutritionCases()

const THIN = {
  per_serving: { calories: 91 }, total: { calories: 364 }, matched: 1, usable: 4, source: 'auto', servings: 4, coverage: 0.399,
  breakdown: [{ index: 0, food: 'flour', matched: false, grams: null, kcal: null }],
}

test('the edit dialog does not offer hidden values to be pinned as manual', async ({ page }) => {
  await page.route(/\/api\/kitchen\/recipes\/r1(\?.*)?$/, (route) => route.fulfill({ json: { ...recipe('r1'), servings: 4, nutrition: THIN } }))
  await page.goto('/library/r1')
  await expect(page.getByText('Not enough data')).toBeVisible()
  await page.getByRole('button', { name: 'Edit values' }).click()
  await expect(page.getByLabel(/^Calories/)).toHaveValue('')
})

test('a library card marks a partly counted estimate in words', async ({ page }) => {
  const card = (id: string, calories: number, nutrition_coverage: number) => ({
    id, slug: id, name: `Card ${id}`, description: '', servings: 4, total_minutes: null, image_url: null, tags: [], favorite: false,
    rating: null, last_cooked: null, cook_count: 0, calories, nutrition_coverage, source_kind: 'manual', language: 'en', created_at: '2026-12-01 10:00:00',
  })
  await page.route(/\/api\/kitchen\/recipes(\?.*)?$/, (route) =>
    route.fulfill({ json: { items: [card('a', 90, 0.6), card('b', 80, 0.9)], total: 2, limit: 48, offset: 0 } }))
  await page.goto('/library')
  await expect(page.getByRole('link', { name: /Card a/ }).getByText('Incomplete estimate')).toBeVisible()
  await expect(page.getByRole('link', { name: /Card b/ }).getByText('Incomplete estimate')).toHaveCount(0)
})
