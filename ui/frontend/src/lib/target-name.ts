/**
 * Display name for an upload target the server stored or sent (a job's output_target, a pending upload's, the
 * targets in a stage message). The server writes uploaders.TARGET_LABELS ('Library', 'Tandoor', 'Mealie'),
 * several of them joined by ' & ', 'no target' (format_targets with none enabled), 'none' (upload skipped) and,
 * for an empty value, ui/app.py's 'recipe manager'; older rows hold the ids ('library', 'tandoor', 'mealie').
 * Product names stay as they are; a value this module does not know is shown as stored.
 */

type Translate = (key: string, options?: Record<string, string>) => string

const TRANSLATED: Record<string, string> = {
  library: 'library',
  'no target': 'noTarget',
  none: 'noTarget',
  'recipe manager': 'recipeManager',
  'the recipe manager': 'recipeManager',
}
const PRODUCTS: Record<string, string> = { tandoor: 'Tandoor', mealie: 'Mealie' }

function partName(part: string, t: Translate): string {
  const name = part.trim().toLowerCase()
  if (Object.hasOwn(TRANSLATED, name)) return t(`job.stageMessage.targetNames.${TRANSLATED[name]}`)
  if (Object.hasOwn(PRODUCTS, name)) return PRODUCTS[name]
  return part.trim()
}

/**
 * `text` as a bidi isolate (FSI…PDI), so a Latin name inside a Hebrew line acts as one neutral unit and does not
 * merge with a Latin neighbour (a URL host after ' · ') into a run that moves away from its arrow or label.
 */
export function isolate(text: string): string {
  return `\u2068${text}\u2069`
}

/** The output_target in the UI language; an empty one reads as "recipe manager", like the server's fallback. */
export function targetName(raw: string | null | undefined, t: Translate): string {
  const value = (raw ?? '').trim()
  if (!value) return t('job.stageMessage.targetNames.recipeManager')
  return value
    .split(' & ')
    .map((part) => partName(part, t))
    .join(t('job.stageMessage.targetNames.joiner'))
}
