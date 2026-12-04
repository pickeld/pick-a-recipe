// Must match the title_key of each rule in contracts/parity.yaml; route-titles.test.ts checks it.
export const ROUTE_TITLES: Record<string, string> = {
  '/': 'nav.extraction',
  '/jobs/:jobId': 'nav.jobProgress',
  '/tasks': 'nav.tasks',
  '/settings': 'nav.settings',
  '/library': 'nav.library',
  '/library/:recipeId': 'nav.library',
  '/library/:recipeId/cook': 'cook.title',
  '/library/:recipeId/edit': 'editor.editTitle',
  '/library/:recipeId/plan': 'plan.addTitle',
  '/planner': 'nav.planner',
  '/events': 'nav.events',
  '/events/:eventId': 'nav.events',
  '/shopping': 'nav.shopping',
  '/import': 'nav.import',
  '/import/:token/options': 'import.optionsTitle',
  '/cook-log': 'nav.cookLog',
  '/s/:token': 'share.sharedWithYou',
}

export const FALLBACK_TITLE = 'nav.app'

function matches(pattern: string, path: string): boolean {
  const want = pattern.split('/')
  const got = path.split('/')
  return want.length === got.length && want.every((part, i) => (part.startsWith(':') ? got[i] !== '' : part === got[i]))
}

/** i18n key of the screen title for a pathname (no query or hash). */
export function titleKey(path: string): string {
  const trimmed = path.length > 1 ? path.replace(/\/+$/, '') : path
  if (Object.hasOwn(ROUTE_TITLES, trimmed)) return ROUTE_TITLES[trimmed]
  const pattern = Object.keys(ROUTE_TITLES).find((candidate) => candidate.includes(':') && matches(candidate, trimmed))
  return pattern ? ROUTE_TITLES[pattern] : FALLBACK_TITLE
}
