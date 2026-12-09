import type { Page, Request } from '@playwright/test'

import { recipe } from '../fixtures.ts'

type Row = {
  id: number; position: number; section: string; food: string; quantity: string; unit: string; notes: string; raw: string
  optional: boolean; scalable: boolean
}

const row = (id: number, position: number, food: string, quantity: string, unit: string, notes = ''): Row => ({
  id, position, section: '', food, quantity, unit, notes, raw: [quantity, unit, food].filter(Boolean).join(' ') + (notes ? `, ${notes}` : ''),
  optional: false, scalable: true,
})

const view = (r: Row) => ({ ...r, amount: null, amount_max: null, display_quantity: r.quantity, display_unit: r.unit })
const COMPARED = ['food', 'quantity', 'unit', 'notes', 'section', 'raw', 'optional', 'scalable'] as const

const BUTTER = row(2, 1, 'butter', '50', 'g', 'melted')

/** What the API returns for a swap of butter: bound to its row id, with the row as stored. */
export const SWAP = {
  kind: 'swap', ingredient_id: 2, ingredient_position: 1,
  source: { food: 'butter', quantity: '50', unit: 'g', notes: 'melted', section: '', raw: BUTTER.raw, optional: false, scalable: true },
  replacement: { food: 'olive oil', quantity: '3', unit: 'tbsp', notes: '', section: '' },
  why: 'Dairy free',
}

export const SWAP_B = {
  ...SWAP, ingredient_id: 12,
  source: { food: 'sugar', quantity: '100', unit: 'g', notes: '', section: '', raw: '100 g sugar', optional: false, scalable: true },
  replacement: { food: 'honey', quantity: '2', unit: 'tbsp', notes: '', section: '' },
}

type Sent = { url: string; body: Record<string, unknown> }
export type Seen = {
  chat: Request[]; swaps: Sent[]; undos: Sent[]; conflictNext: boolean; gate: Promise<void> | null
  /** Each recipe's revision; raise one to stand for an edit made after a swap. */
  revisions: Record<string, number>
}
type Reply = { status?: number; json: unknown }

/**
 * Recipes `a` (flour, butter) and `b` (flour, sugar), and the slug `pancakes` for `a`. The chat endpoint
 * answers `reply(body, recipeId)`. The swap endpoint is the server's rule: a row is replaced only while it still
 * equals `expected`, otherwise 409; `conflictNext` forces one 409, `gate` holds a response back. Its undo token
 * gives the row back only while the recipe's revision is the one the swap left, otherwise 409 `recipe_changed`.
 */
export async function stubRecipeChat(page: Page, reply: (body: Record<string, unknown>, id: string) => Reply): Promise<Seen> {
  const seen: Seen = { chat: [], swaps: [], undos: [], conflictNext: false, gate: null, revisions: { a: 0, b: 0 } }
  const snapshots: Record<string, { id: string; at: number; stored: Row; revision: number }> = {}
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
    const body = req.postDataJSON() as { expected: Record<string, unknown>; replacement: Record<string, string> }
    seen.swaps.push({ url: new URL(req.url()).pathname, body })
    await seen.gate
    const list = rows[id]
    const at = list?.findIndex((r) => r.id === ingredientId) ?? -1
    const stored = list?.[at]
    if (!stored) return route.fulfill({ status: 404, json: { error: 'Not found' } })
    if (seen.conflictNext || !COMPARED.every((k) => stored[k] === body.expected[k])) {
      seen.conflictNext = false
      return route.fulfill({ status: 409, json: { error: 'That ingredient changed since it was read', code: 'ingredient_changed' } })
    }
    const r = body.replacement
    list[at] = { ...stored, ...r, raw: [r.quantity, r.unit, r.food].filter(Boolean).join(' ') }
    const revision = ++seen.revisions[id]
    const token = `tok-${seen.swaps.length}`
    snapshots[token] = { id, at, stored, revision }
    return route.fulfill({ json: { recipe: { ...recipe(id), ingredients: list.map(view) }, undo_token: token, revision } })
  })
  await page.route(/\/api\/kitchen\/recipes\/([^/]+)\/ingredients\/(\d+)\/swap\/undo$/, (route) => {
    const req = route.request()
    const body = req.postDataJSON() as { token: string }
    seen.undos.push({ url: new URL(req.url()).pathname, body })
    const snap = snapshots[body.token]
    if (!snap) return route.fulfill({ status: 409, json: { error: 'This swap can no longer be undone', code: 'undo_expired' } })
    delete snapshots[body.token]
    if (seen.revisions[snap.id] !== snap.revision) {
      return route.fulfill({ status: 409, json: { error: 'The recipe changed since the swap', code: 'recipe_changed' } })
    }
    rows[snap.id][snap.at] = snap.stored
    const revision = ++seen.revisions[snap.id]
    return route.fulfill({ json: { recipe: { ...recipe(snap.id), ingredients: rows[snap.id].map(view) }, revision } })
  })
  return seen
}
