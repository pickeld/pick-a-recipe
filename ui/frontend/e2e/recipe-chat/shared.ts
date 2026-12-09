import type { Page, Request } from '@playwright/test'

import { recipe } from '../fixtures.ts'

type Row = { id: number; position: number; section: string; food: string; quantity: string; unit: string; notes: string; raw: string }

const row = (id: number, position: number, food: string, quantity: string, unit: string, notes = ''): Row => ({
  id, position, section: '', food, quantity, unit, notes, raw: [quantity, unit, food].filter(Boolean).join(' ') + (notes ? `, ${notes}` : ''),
})

const view = (r: Row) => ({ ...r, optional: false, scalable: true, amount: null, amount_max: null, display_quantity: r.quantity, display_unit: r.unit })

const BUTTER = row(2, 1, 'butter', '50', 'g', 'melted')

/** What the API returns for a swap of butter: bound to its row id, with the row as stored. */
export const SWAP = {
  kind: 'swap', ingredient_id: 2, ingredient_position: 1,
  source: { food: 'butter', quantity: '50', unit: 'g', notes: 'melted', section: '', raw: BUTTER.raw },
  replacement: { food: 'olive oil', quantity: '3', unit: 'tbsp', notes: '', section: '' },
  why: 'Dairy free',
}

export const SWAP_B = {
  ...SWAP, ingredient_id: 12,
  source: { food: 'sugar', quantity: '100', unit: 'g', notes: '', section: '', raw: '100 g sugar' },
  replacement: { food: 'honey', quantity: '2', unit: 'tbsp', notes: '', section: '' },
}

export type Seen = { chat: Request[]; swaps: { url: string; body: Record<string, unknown> }[]; conflictNext: boolean; gate: Promise<void> | null }
type Reply = { status?: number; json: unknown }

/**
 * Recipes `a` (flour, butter) and `b` (flour, sugar), and the slug `pancakes` for `a`. The chat endpoint
 * answers `reply(body, recipeId)`. The swap endpoint is the server's rule: a row is replaced only while it still
 * equals `expected`, otherwise 409; `conflictNext` forces one 409, `gate` holds a response back.
 */
export async function stubRecipeChat(page: Page, reply: (body: Record<string, unknown>, id: string) => Reply): Promise<Seen> {
  const seen: Seen = { chat: [], swaps: [], conflictNext: false, gate: null }
  const rows: Record<string, Row[]> = {
    a: [row(1, 0, 'flour', '200', 'g'), BUTTER],
    b: [row(11, 0, 'flour', '200', 'g'), row(12, 1, 'sugar', '100', 'g')],
  }
  const bySlug: Record<string, string> = { pancakes: 'a' }
  await page.route(/\/api\/kitchen\/recipes\/([^/?]+)(\?.*)?$/, (route) => {
    const req = route.request()
    const ref = decodeURIComponent(new URL(req.url()).pathname.split('/').pop() ?? '')
    const id = bySlug[ref] ?? ref
    if (!rows[id]) return route.fulfill({ status: 404, json: { error: 'Not found' } })
    const units = new URL(req.url()).searchParams.get('units') ?? 'original'
    return route.fulfill({
      json: { ...recipe(id), slug: bySlug[ref] ? ref : id, units, servings: 4, base_servings: 4, ingredients: rows[id].map(view) },
    })
  })
  await page.route(/\/api\/kitchen\/recipes\/([^/]+)\/ai\/chat(\?.*)?$/, (route) => {
    seen.chat.push(route.request())
    const id = decodeURIComponent(new URL(route.request().url()).pathname.split('/').at(-3) ?? '')
    const { status = 200, json } = reply(route.request().postDataJSON() as Record<string, unknown>, id)
    return route.fulfill({ status, json })
  })
  await page.route(/\/api\/kitchen\/recipes\/([^/]+)\/ingredients\/(\d+)\/swap$/, async (route) => {
    const req = route.request()
    const parts = new URL(req.url()).pathname.split('/')
    const [id, ingredientId] = [decodeURIComponent(parts.at(-4) ?? ''), Number(parts.at(-2))]
    const body = req.postDataJSON() as { expected: Record<string, string>; replacement: Record<string, string> }
    seen.swaps.push({ url: new URL(req.url()).pathname, body })
    await seen.gate
    const list = rows[id]
    const at = list?.findIndex((r) => r.id === ingredientId) ?? -1
    const stored = list?.[at]
    const same = stored && ['food', 'quantity', 'unit', 'notes', 'section'].every((k) => (stored as unknown as Record<string, string>)[k] === body.expected[k])
    if (!stored) return route.fulfill({ status: 404, json: { error: 'Not found' } })
    if (seen.conflictNext || !same) {
      seen.conflictNext = false
      return route.fulfill({ status: 409, json: { error: 'That ingredient changed since it was read', code: 'ingredient_changed' } })
    }
    const next = { ...stored, ...body.replacement, raw: body.replacement.raw || [body.replacement.quantity, body.replacement.unit, body.replacement.food].filter(Boolean).join(' ') }
    list[at] = next
    return route.fulfill({ json: {
      recipe: { ...recipe(id), ingredients: list.map(view) },
      previous: { ...stored, links: [0] },
      applied: next,
    } })
  })
  return seen
}
