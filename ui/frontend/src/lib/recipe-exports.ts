/**
 * The file exports a recipe offers in its menu. Each is a same-origin URL the
 * server answers with `Content-Disposition: attachment`, so `platform.download`
 * saves it in the browser and through the app's download handling alike.
 */

export type RecipeExportFormat = 'json' | 'cooklang'

/** In menu order, with the `recipe.*` locale key of each item's label. */
export const RECIPE_EXPORTS = [
  { format: 'json', labelKey: 'recipe.exportJson' },
  { format: 'cooklang', labelKey: 'recipe.exportCooklang' },
] as const satisfies ReadonlyArray<{ format: RecipeExportFormat; labelKey: `recipe.${string}` }>

const SUFFIX: Record<RecipeExportFormat, string> = { json: '', cooklang: '.cook' }

export function recipeExportUrl(id: string, format: RecipeExportFormat = 'json'): string {
  return `/api/kitchen/recipes/${encodeURIComponent(id)}/export${SUFFIX[format]}`
}
