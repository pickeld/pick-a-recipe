/**
 * Smart collections: a library filter saved under a name (kitchen/smart.py).
 * The server stores the rules, never recipe ids, and runs them on every read.
 */

import { KOSHER_VALUES, type KosherValue } from './kosher.ts'

export const SORTS = ['newest', 'name', 'rating', 'quickest', 'recently_cooked', 'least_recent', 'random'] as const
export type Sort = (typeof SORTS)[number]

export const SOURCE_KINDS = ['video', 'web', 'upload', 'manual', 'import', 'ai'] as const
export type SourceKind = (typeof SOURCE_KINDS)[number]

/** The stored rules; the server answers with every key. */
export interface SmartFilter {
  q: string
  tags: string[]
  exclude_tags: string[]
  exclude_ingredients: string[]
  max_minutes: number | null
  kosher: KosherValue | null
  min_rating: number | null
  favorites: boolean
  creator: string | null
  source_kind: SourceKind | null
  sort: Sort
}

export type TagState = 'include' | 'exclude'

/** The library screen's filter controls. */
export interface LibraryFilter {
  q: string
  sort: string
  favorites: boolean
  maxTime: number | null
  tagStates: Record<string, TagState>
  excludeFoods: string[]
  kosher: KosherValue | null
  minRating: number | null
  creator: string | null
  source: SourceKind | null
}

export const EMPTY_FILTER: LibraryFilter = {
  q: '', sort: 'newest', favorites: false, maxTime: null, tagStates: {}, excludeFoods: [],
  kosher: null, minRating: null, creator: null, source: null,
}

// The server's bounds (kitchen/smart.py): longer input would be refused, not trimmed.
const MAX_LIST = 20
const MAX_ITEM = 60
const MAX_TEXT = 200

const isSort = (s: string): s is Sort => (SORTS as readonly string[]).includes(s)
const tagsIn = (states: Record<string, TagState>, want: TagState) =>
  Object.entries(states).filter(([, s]) => s === want).map(([name]) => name)
const names = (list: string[]) => list.map((n) => n.trim()).filter((n) => n && n.length <= MAX_ITEM).slice(0, MAX_LIST)

/** The rules to save for what the library shows now. */
export function toSmartFilter(f: LibraryFilter): SmartFilter {
  return {
    q: f.q.trim().slice(0, MAX_TEXT),
    tags: names(tagsIn(f.tagStates, 'include')),
    exclude_tags: names(tagsIn(f.tagStates, 'exclude')),
    exclude_ingredients: names(f.excludeFoods),
    max_minutes: f.maxTime,
    kosher: f.kosher,
    min_rating: f.minRating,
    favorites: f.favorites,
    creator: f.creator ? f.creator.slice(0, MAX_TEXT) : null,
    source_kind: f.source,
    sort: isSort(f.sort) ? f.sort : 'newest',
  }
}

/** The library controls set to a collection's rules, to change them in place. */
export function fromSmartFilter(s: SmartFilter): LibraryFilter {
  const tagStates: Record<string, TagState> = {}
  for (const tag of s.tags) tagStates[tag] = 'include'
  for (const tag of s.exclude_tags) tagStates[tag] = 'exclude'
  return {
    q: s.q,
    sort: s.sort,
    favorites: s.favorites,
    maxTime: s.max_minutes,
    tagStates,
    excludeFoods: [...s.exclude_ingredients],
    kosher: s.kosher && KOSHER_VALUES.includes(s.kosher) ? s.kosher : null,
    minRating: s.min_rating,
    creator: s.creator,
    source: s.source_kind,
  }
}

/** One rule as the screen lists it: a translation key under `smart.rules` and its value. */
export type Rule =
  | { key: 'q' | 'tag' | 'excludeTag' | 'excludeIngredient' | 'creator'; value: string }
  | { key: 'maxMinutes' | 'minRating'; value: number }
  | { key: 'kosher'; value: KosherValue }
  | { key: 'source'; value: SourceKind }
  | { key: 'favorites' }
  | { key: 'sort'; value: Sort }

/** The rules in reading order; the sort only when it is not the default. */
export function describeRules(s: SmartFilter): Rule[] {
  const rules: Rule[] = []
  if (s.q) rules.push({ key: 'q', value: s.q })
  for (const tag of s.tags) rules.push({ key: 'tag', value: tag })
  for (const tag of s.exclude_tags) rules.push({ key: 'excludeTag', value: tag })
  for (const food of s.exclude_ingredients) rules.push({ key: 'excludeIngredient', value: food })
  if (s.favorites) rules.push({ key: 'favorites' })
  if (s.min_rating) rules.push({ key: 'minRating', value: s.min_rating })
  if (s.kosher) rules.push({ key: 'kosher', value: s.kosher })
  if (s.source_kind) rules.push({ key: 'source', value: s.source_kind })
  if (s.creator) rules.push({ key: 'creator', value: s.creator })
  if (s.max_minutes) rules.push({ key: 'maxMinutes', value: s.max_minutes })
  if (s.sort !== 'newest') rules.push({ key: 'sort', value: s.sort })
  return rules
}
