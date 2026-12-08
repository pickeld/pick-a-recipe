/**
 * A tag's colour: the same name always gets the same one, so a tag reads the same on every recipe and in the
 * library's filter. Chosen by the name, not stored. Each tone has a light and a dark form.
 */
const TONES = [
  'bg-rose-100 text-rose-800 hover:bg-rose-200 dark:bg-rose-950 dark:text-rose-200 dark:hover:bg-rose-900',
  'bg-orange-100 text-orange-800 hover:bg-orange-200 dark:bg-orange-950 dark:text-orange-200 dark:hover:bg-orange-900',
  'bg-amber-100 text-amber-900 hover:bg-amber-200 dark:bg-amber-950 dark:text-amber-200 dark:hover:bg-amber-900',
  'bg-lime-100 text-lime-800 hover:bg-lime-200 dark:bg-lime-950 dark:text-lime-200 dark:hover:bg-lime-900',
  'bg-emerald-100 text-emerald-800 hover:bg-emerald-200 dark:bg-emerald-950 dark:text-emerald-200 dark:hover:bg-emerald-900',
  'bg-sky-100 text-sky-800 hover:bg-sky-200 dark:bg-sky-950 dark:text-sky-200 dark:hover:bg-sky-900',
  'bg-violet-100 text-violet-800 hover:bg-violet-200 dark:bg-violet-950 dark:text-violet-200 dark:hover:bg-violet-900',
  'bg-pink-100 text-pink-800 hover:bg-pink-200 dark:bg-pink-950 dark:text-pink-200 dark:hover:bg-pink-900',
] as const

export const TAG_TONE_COUNT = TONES.length

export function tagToneIndex(name: string): number {
  let hash = 0
  for (const ch of name.trim().toLowerCase()) hash = (hash * 31 + ch.codePointAt(0)!) >>> 0
  return hash % TONES.length
}

export function tagTone(name: string): string {
  return TONES[tagToneIndex(name)]
}
