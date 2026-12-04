import { open } from '../fixtures.ts'
import { expect, test } from '../nav-pr1/fixtures.ts'

const USER = { user: 'cook', is_admin: false, auth_mode: 'local', local_auth_enabled: true }
const SUMMARY = {
  id: 'r1', slug: 'r1', name: 'Lemon pasta', description: '', servings: 2, total_minutes: 20, image_url: null, tags: [], favorite: false,
  rating: null, last_cooked: null, cook_count: 0, calories: 70, source_kind: 'manual', language: 'en', created_at: '2026-12-01 10:00:00',
}

test.use({ locale: 'he-IL' })

test.beforeEach(async ({ api }) => {
  api
    .on('GET /api/me', USER)
    .on('GET /api/config', { library_enabled: 'true' })
    .on('GET /api/kitchen/recipes', { items: [SUMMARY], total: 1, limit: 300, offset: 0 })
    .on('GET /api/kitchen/shopping/lists', { lists: [{ id: 1, name: 'Shopping list', open_items: 3 }, { id: 2, name: 'Weekly', open_items: 0 }] })
    .on('GET /api/kitchen/shopping', { list_id: 1, aisles: [], groups: [], checked: [], excluded: [] })
})

test('the library search has a name and a card says its name first', async ({ page }) => {
  await open(page, '/library')
  await expect(page.getByRole('searchbox', { name: 'חיפוש בספרייה' })).toBeVisible()
  const card = page.getByRole('link', { name: /Lemon pasta/ })
  await expect(card).toBeVisible()
  expect((await card.textContent())?.trim().startsWith('Lemon pasta')).toBe(true)
  // The photo still sits above the name.
  const photo = await card.locator('div.order-first').boundingBox()
  const name = await card.getByRole('heading', { name: 'Lemon pasta' }).boundingBox()
  expect(photo && name && photo.y < name.y).toBe(true)
})

test('the default shopping list reads in Hebrew and the empty toaster is no swipe stop', async ({ page }) => {
  await open(page, '/shopping')
  await expect(page.getByRole('combobox', { name: 'רשימה' })).toHaveText('רשימת קניות (3)')
  // Still a live region for sonner toasts, but unnamed (so no region) and not focusable.
  const toaster = page.locator('section[aria-live="polite"][data-react-aria-top-layer]')
  await expect(toaster).toHaveAttribute('aria-label', '')
  await expect(toaster).not.toHaveAttribute('tabindex', /.*/)
  await expect(page.getByRole('region', { name: /התראות/ })).toHaveCount(0)
})
