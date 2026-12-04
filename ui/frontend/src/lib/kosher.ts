/**
 * Kosher category of a recipe, as the server reports it (kitchen/kosher.py).
 *
 * A "suggested" value comes from keywords and is never a ruling; a "user"
 * value is what someone set on the recipe page.
 */

export type KosherValue = 'meat' | 'dairy' | 'parve' | 'mixed' | 'unknown'
export const KOSHER_VALUES: KosherValue[] = ['meat', 'dairy', 'parve', 'mixed', 'unknown']
/** What a user may set; "mixed" and "unknown" only describe the classifier's doubt. */
export const KOSHER_USER_VALUES = ['meat', 'dairy', 'parve'] as const
export type KosherUserValue = (typeof KOSHER_USER_VALUES)[number]

export interface KosherInfo {
  value: KosherValue
  source: 'suggested' | 'user'
  suggested: KosherValue
  /** Foods behind the suggestion; only on the full recipe. */
  because?: { meat: string[]; dairy: string[]; unknown: string[] }
}

/**
 * Whether the recipes in one meal slot mix meat and dairy. Only meat, dairy
 * and mixed values count: "unknown" and "parve" never warn.
 */
export function mixesMeatAndDairy(values: (KosherValue | null | undefined)[]): boolean {
  if (values.includes('mixed')) return true
  return values.includes('meat') && values.includes('dairy')
}
