import type { Page, Request } from '@playwright/test'

import { sent, test as base } from '../fixtures.ts'

export { expect } from '../fixtures.ts'

export const RECIPE_ID = 'r1'
export const DETAIL = `/library/${RECIPE_ID}`

// Shaped like Recipe, PlanResponse and ShoppingPayload in src/lib/kitchen.ts, which this tsconfig cannot load (its `@/` imports).
export const RECIPE = {
  id: RECIPE_ID, slug: 'tomato-soup', name: 'Tomato soup', description: '', servings: 4, base_servings: 4, yield_text: '4',
  prep_time: '', cook_time: '', total_time: '', total_minutes: null, source_url: '', source_kind: 'manual', language: 'en',
  cuisine: '', category: '', tags: [], images: [], image_url: null,
  ingredients: [{
    id: 1, position: 0, section: '', food: 'tomatoes', quantity: '6', unit: '', notes: '', raw: '6 tomatoes', optional: false,
    scalable: true, amount: 6, amount_max: null, display_quantity: '6', display_unit: '',
  }],
  steps: [{ position: 0, section: '', text: 'Simmer the tomatoes.', timers: [{ seconds: 600, max_seconds: null, label: '10 min' }], ingredient_refs: [0] }],
  nutrition: null, collections: [], user: { favorite: false, rating: null, note: '', cook_count: 0, last_cooked: null },
  units: 'original', created_by: 'cook', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z', share_links: 1,
}

const EMPTY_SHOPPING = { list_id: 1, groups: [], checked: [], excluded: [], aisles: [] }

function plan(start: string) {
  return {
    entries: [{
      id: 7, date: start, slot: 'dinner', position: 0, recipe_id: RECIPE_ID, title: RECIPE.name, custom_title: '', servings: 4,
      recipe_servings: 4, total_minutes: null, image_url: null, leftover_of: null, note: '', per_serving: null, created_by: 'cook',
    }],
    nutrition: {},
  }
}

/** Every kitchen request the page made, so a case can check what reached the server. */
export type Calls = Request[]

export const visits = (page: Page) => sent(page, 'app', 'visitProposed')

export const toastAction = (page: Page, name: string) =>
  page.getByRole('region', { name: /^Notifications/ }).getByRole('button', { name, exact: true })

export const test = base.extend<{ calls: Calls }>({
  calls: [async ({ context }, provide) => {
    const calls: Calls = []
    // Registered after the base fixtures' catch-all, so these run first and fall back to it.
    await context.route(/\/api\/kitchen\//, (route) => {
      const request = route.request()
      const url = new URL(request.url())
      const key = `${request.method()} ${url.pathname}`
      calls.push(request)
      if (key === `GET /api/kitchen/recipes/${RECIPE_ID}`) return route.fulfill({ json: RECIPE })
      if (key === `POST /api/kitchen/recipes/${RECIPE_ID}/cooked`) return route.fulfill({ json: { id: 1 } })
      if (key === `DELETE /api/kitchen/recipes/${RECIPE_ID}`) return route.fulfill({ json: { status: 'deleted' } })
      if (key === 'GET /api/kitchen/collections') return route.fulfill({ json: { collections: [] } })
      if (key === 'GET /api/kitchen/plan') return route.fulfill({ json: plan(url.searchParams.get('start') ?? '') })
      if (key === 'GET /api/kitchen/shopping') return route.fulfill({ json: EMPTY_SHOPPING })
      if (key === 'POST /api/kitchen/shopping/generate') {
        const body = request.postDataJSON() as Record<string, unknown>
        const fromPlan = typeof body.start === 'string' && typeof body.end === 'string' && !('recipe_id' in body)
        const fromRecipe = body.recipe_id === RECIPE_ID && !('start' in body)
        if (!fromPlan && !fromRecipe) return route.fulfill({ status: 400, json: { error: 'unexpected body' } })
        return route.fulfill({ json: { ...EMPTY_SHOPPING, added: 2, ...(fromPlan ? { recipes: 1 } : {}) } })
      }
      return route.fallback()
    })
    await provide(calls)
  }, { auto: true }],
})

export const callsTo = (calls: Calls, method: string, pathname: string) =>
  calls.filter((r) => r.method() === method && new URL(r.url()).pathname === pathname)
