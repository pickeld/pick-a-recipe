/**
 * Sous Chef's recipe mode: the pure parts, so node tests can reach them.
 * The request itself is `kitchen.chatRecipe`; the model returns structured swaps and the server validates them.
 */
import type { Ingredient, IngredientInput } from './kitchen.ts'

/** The server refuses longer messages with 400. */
export const CHAT_MESSAGE_MAX = 400
export const CHAT_HISTORY_TURNS = 8

export interface SwapProposal {
  kind: 'swap'
  ingredient_position: number
  new_food: string
  new_quantity: string
  new_unit: string
  new_notes: string
  why: string
}

export interface RecipeChatReply {
  reply: string
  proposals: SwapProposal[]
}

/**
 * The recipe a path is about: /library/:id, or a sub-route of it other than the editor (a swap would
 * land under unsaved edits) and cook mode (which has its own step question). Null elsewhere.
 */
export function recipeModeId(pathname: string): string | null {
  const m = /^\/library\/([^/]+)(?:\/(plan))?\/?$/.exec(pathname)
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

export function proposalLine(p: SwapProposal): string {
  return ingredientLine({ quantity: p.new_quantity, unit: p.new_unit, food: p.new_food, notes: p.new_notes })
}

/** The stored ingredients as editor rows, so a PATCH with them changes nothing. */
export function ingredientInputs(ingredients: Ingredient[]): Exclude<IngredientInput, string>[] {
  return ingredients.map((i) => ({
    raw: i.raw, section: i.section, food: i.food, quantity: i.quantity, unit: i.unit, notes: i.notes,
    optional: i.optional, scalable: i.scalable,
  }))
}

/**
 * The list with the proposed swap applied, or null when the recipe no longer matches the proposal
 * (the position is gone or holds another food than `expectedFood`, the food shown on the card).
 * The new row keeps its section and optional flag; its raw text and scalability are rebuilt by the server.
 */
export function applySwap(ingredients: Ingredient[], p: SwapProposal, expectedFood: string): IngredientInput[] | null {
  const old = ingredients[p.ingredient_position]
  if (!old || old.food !== expectedFood) return null
  const rows = ingredientInputs(ingredients)
  rows[p.ingredient_position] = {
    raw: '', section: old.section, food: p.new_food, quantity: p.new_quantity, unit: p.new_unit, notes: p.new_notes,
    optional: old.optional,
  }
  return rows
}

/** What an Undo sends: the list as it was before the swap. */
export function undoRows(before: Ingredient[]): IngredientInput[] {
  return ingredientInputs(before)
}

export interface HistoryTurn { role: 'user' | 'assistant'; text: string }

export function chatHistory(turns: ({ role: 'user'; text: string } | { role: 'assistant'; reply: string })[]): HistoryTurn[] {
  return turns.slice(-CHAT_HISTORY_TURNS).map((t) => (t.role === 'user' ? { role: 'user', text: t.text } : { role: 'assistant', text: t.reply }))
}
