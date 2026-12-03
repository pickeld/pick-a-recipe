/**
 * A stored translation of a recipe (kitchen/translate.py) and how it is shown.
 * Only words are translated; amounts, units and everything else stay the
 * original's, so scaling and nutrition keep working on the translated view.
 */
import type { Recipe } from './kitchen.ts'

export const TRANSLATION_LANGUAGES = ['en', 'he'] as const
export type TranslationLanguage = (typeof TRANSLATION_LANGUAGES)[number]

export interface TranslationInfo {
  lang: TranslationLanguage
  stale: boolean
  updated_at: string
}

export interface RecipeTranslation extends TranslationInfo {
  dir: 'rtl' | 'ltr'
  name: string
  description: string
  ingredients: { food: string; notes: string; section: string }[]
  steps: { text: string; section: string }[]
}

type Translatable = Pick<Recipe, 'name' | 'description' | 'ingredients' | 'steps'>

/** The recipe with the translation's words laid over it, item by item in order. */
export function applyTranslation<R extends Translatable>(recipe: R, tr: RecipeTranslation): R {
  return {
    ...recipe,
    name: tr.name || recipe.name,
    description: tr.description,
    ingredients: recipe.ingredients.map((ing, i) => {
      const words = tr.ingredients[i]
      return words ? { ...ing, food: words.food || ing.food, notes: words.notes, section: words.section } : ing
    }),
    steps: recipe.steps.map((step, i) => {
      const words = tr.steps[i]
      return words ? { ...step, text: words.text || step.text, section: words.section } : step
    }),
  }
}
