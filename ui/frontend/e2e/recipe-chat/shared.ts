import type { Page, Request } from '@playwright/test'

import { recipe } from '../fixtures.ts'

const ingredient = (position: number, food: string, quantity: string, unit: string, notes = '') => ({
  id: position + 1, position, section: '', food, quantity, unit, notes, raw: [quantity, unit, food].filter(Boolean).join(' ') + (notes ? `, ${notes}` : ''),
  optional: false, scalable: true, amount: null, amount_max: null, display_quantity: quantity, display_unit: unit,
})

export const SWAP = {
  kind: 'swap', ingredient_position: 1, new_food: 'olive oil', new_quantity: '3', new_unit: 'tbsp', new_notes: '', why: 'Dairy free',
}

export type Seen = { chat: Request[]; patches: Record<string, unknown>[] }

/**
 * Recipe `a` with flour and butter. The chat endpoint answers `reply` for each message; a PATCH of the
 * ingredient list is kept and served by the next GET, as the server would.
 */
export async function stubRecipeChat(page: Page, reply: (body: Record<string, unknown>) => { status?: number; json: unknown }): Promise<Seen> {
  const seen: Seen = { chat: [], patches: [] }
  let ingredients = [ingredient(0, 'flour', '200', 'g'), ingredient(1, 'butter', '50', 'g', 'melted')]
  await page.route(/\/api\/kitchen\/recipes\/a(\?.*)?$/, (route) => {
    const req = route.request()
    if (req.method() === 'PATCH') {
      const patch = req.postDataJSON() as { ingredients: Record<string, string>[] }
      seen.patches.push(patch as unknown as Record<string, unknown>)
      ingredients = patch.ingredients.map((row, n) => ingredient(n, row.food, row.quantity, row.unit, row.notes))
        // As the server does: an empty raw is rebuilt, a given one is kept.
        .map((row, n) => ({ ...row, raw: patch.ingredients[n].raw || row.raw }))
    }
    return route.fulfill({ json: { ...recipe('a'), ingredients } })
  })
  await page.route(/\/api\/kitchen\/recipes\/a\/ai\/chat(\?.*)?$/, (route) => {
    seen.chat.push(route.request())
    const { status = 200, json } = reply(route.request().postDataJSON() as Record<string, unknown>)
    return route.fulfill({ status, json })
  })
  return seen
}
