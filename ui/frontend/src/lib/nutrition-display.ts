import type { Nutrition } from './kitchen.ts'

/** Below this share of the recipe counted, no values are shown. Mirrors NUTRITION_MIN_SHARE in kitchen/recipes.py. */
export const NUTRITION_MIN_SHARE = 0.4
/** From this share up, values are shown without a label. */
export const NUTRITION_FULL_SHARE = 0.8

export type NutritionLevel = 'full' | 'incomplete' | 'insufficient'

/** Share of a computed estimate that was counted: weighed-gram coverage, else matched/usable lines. */
export function nutritionShare(n: Pick<Nutrition, 'coverage' | 'matched' | 'usable'>): number {
  if (typeof n.coverage === 'number') return n.coverage
  return n.usable ? n.matched / n.usable : 0
}

/** The level a share falls in. A null share (hand-entered values) is always full. */
export function nutritionLevelForShare(share: number | null | undefined): NutritionLevel {
  if (share === null || share === undefined) return 'full'
  if (share >= NUTRITION_FULL_SHARE) return 'full'
  if (share >= NUTRITION_MIN_SHARE) return 'incomplete'
  return 'insufficient'
}

export interface NutritionDisplay {
  level: NutritionLevel
  /** Share counted, null for manual/source values. */
  share: number | null
  /** Per-serving values may be shown (servings known and level is not insufficient). */
  showPerServing: boolean
  /** Whole-recipe values may be shown. */
  showTotal: boolean
  servingsMissing: boolean
  /** Names of the ingredients not counted, for the incomplete and insufficient levels. */
  uncounted: string[]
}

export function nutritionDisplay(n: Nutrition | null | undefined): NutritionDisplay | null {
  if (!n) return null
  const pinned = n.source !== 'auto'
  const share = pinned ? null : nutritionShare(n)
  const level = nutritionLevelForShare(share)
  // Only an explicit null means unknown: a payload without the key (an older server, a cached page) keeps per-serving values.
  const servingsMissing = !pinned && n.servings !== undefined && !(typeof n.servings === 'number' && n.servings > 0)
  const shown = level !== 'insufficient'
  return {
    level,
    share,
    showPerServing: shown && !servingsMissing,
    showTotal: shown,
    servingsMissing,
    uncounted: pinned || level === 'full'
      ? []
      : n.breakdown.filter((b) => !b.matched).map((b) => b.food),
  }
}

/** Calories to print on a card or tile, or null when they should be hidden. */
export function displayCalories(calories: number | null | undefined, share: number | null | undefined): number | null {
  if (!calories) return null
  return nutritionLevelForShare(share) === 'insufficient' ? null : calories
}

/** What to print as "how much was counted": a weighed percentage (one decimal, rounded down so it never crosses a threshold), matched lines for rows without weights, or nothing for hand-entered values. */
export function countedShare(n: Pick<Nutrition, 'coverage' | 'matched' | 'usable' | 'source'>):
  | { kind: 'percent'; pct: number }
  | { kind: 'lines'; matched: number; usable: number }
  | null {
  if (n.source !== 'auto') return null
  if (typeof n.coverage === 'number') return { kind: 'percent', pct: Math.floor(n.coverage * 1000 + 1e-9) / 10 }
  return { kind: 'lines', matched: n.matched, usable: n.usable }
}
