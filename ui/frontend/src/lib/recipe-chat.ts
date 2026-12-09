/**
 * Sous Chef's recipe mode: the pure parts, so node tests can reach them.
 * The requests are `kitchen.chatRecipe`, `kitchen.swapIngredient` and `kitchen.undoSwap`; the model returns structured
 * swaps and the server validates them, applies one only while the row still reads as the card shows it, and keeps
 * what it replaced for an undo while nothing else in the recipe changes.
 */
import { ApiError } from './api.ts'
import type { Recipe } from './kitchen.ts'

/** The server refuses longer messages with 400. */
export const CHAT_MESSAGE_MAX = 400
export const CHAT_HISTORY_TURNS = 8

/** The fields a replacement carries. */
export interface RowFields {
  food: string
  quantity: string
  unit: string
  notes: string
  section: string
}

/** The row as stored: every field the swap endpoint compares before it overwrites them. */
export interface StoredRow extends RowFields {
  raw: string
  optional: boolean
  scalable: boolean
}

/** One swap, bound to the exact row the model saw: `source` is that row as stored. */
export interface SwapProposal {
  kind: 'swap'
  ingredient_id: number
  ingredient_position: number
  source: StoredRow
  replacement: RowFields
  why: string
}

export interface RecipeChatReply {
  reply: string
  proposals: SwapProposal[]
}

export interface SwapResult {
  recipe: Recipe
  undo_token: string
  revision: number
}

export interface SwapBody {
  expected: StoredRow
  replacement: RowFields
}

/**
 * The recipe a path is about: /library/:id. Not its sub-routes: the editor (a swap would land under unsaved
 * edits), cook mode (it has its own step question) and the plan dialog (the browser opens it as a modal that covers
 * the bubble; a direct load or a native sheet has no use for recipe mode). Null elsewhere.
 */
export function recipeModeId(pathname: string): string | null {
  const m = /^\/library\/([^/]+)\/?$/.exec(pathname)
  if (!m) return null
  try {
    return decodeURIComponent(m[1])
  } catch {
    return null
  }
}

export function cleanMessage(text: string): string {
  return text.split(/\s+/).filter(Boolean).join(' ')
}

export function canSend(text: string): boolean {
  const message = cleanMessage(text)
  return message.length > 0 && message.length <= CHAT_MESSAGE_MAX
}

/** One ingredient as a short line, e.g. "50 g butter, melted". */
export function ingredientLine(i: { quantity: string; unit: string; food: string; notes: string }): string {
  const line = [i.quantity, i.unit, i.food].filter(Boolean).join(' ')
  return i.notes ? `${line}, ${i.notes}` : line
}

/** Apply: the row must still be the one the card shows. */
export function swapBody(p: SwapProposal): SwapBody {
  const { food, quantity, unit, notes, section, raw, optional, scalable } = p.source
  const r = p.replacement
  return {
    expected: { food, quantity, unit, notes, section, raw, optional, scalable },
    replacement: { food: r.food, quantity: r.quantity, unit: r.unit, notes: r.notes, section: r.section },
  }
}

/** Why an undo was refused: the recipe changed since the swap, or the undo expired (10 minutes, or a restart). */
export function undoFailure(err: unknown): 'changed' | 'expired' | 'error' {
  if (!(err instanceof ApiError) || err.status !== 409) return 'error'
  return err.code === 'undo_expired' ? 'expired' : 'changed'
}

/** What went wrong with a chat request. 503 says "not configured" only with that code; any other 5xx or a dropped connection is transient. */
export type ChatFailure = 'unavailable' | 'busy' | 'conflict' | 'transient' | 'error'

export function chatFailure(err: unknown): ChatFailure {
  if (!(err instanceof ApiError)) return 'transient'
  if (err.status === 429) return 'busy'
  if (err.status === 409) return 'conflict'
  if (err.status === 503 && err.code === 'ai_not_configured') return 'unavailable'
  return err.status >= 500 ? 'transient' : 'error'
}

/** Whether a page's recipe is shown scaled or converted, so its amounts are not the stored ones. */
export function differsFromStored(shown: Pick<Recipe, 'units' | 'servings' | 'base_servings'> | undefined): boolean {
  if (!shown) return false
  if (shown.units !== 'original') return true
  return shown.servings != null && shown.base_servings != null && shown.servings !== shown.base_servings
}

export interface HistoryTurn { role: 'user' | 'assistant'; text: string }

export function chatHistory(turns: ({ role: 'user'; text: string } | { role: 'assistant'; reply: string })[]): HistoryTurn[] {
  return turns.slice(-CHAT_HISTORY_TURNS).map((t) => (t.role === 'user' ? { role: 'user', text: t.text } : { role: 'assistant', text: t.reply }))
}
