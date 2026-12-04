/**
 * Event menus (kitchen/events.py): grouping dishes by course, the guest
 * stepper's bounds, and the kosher warnings the detail page shows.
 */
import type { Course, EventDish, KosherCheck, Localized } from './kitchen.ts'

export const COURSES: Course[] = ['starter', 'fish', 'soup', 'main', 'side', 'salad', 'dessert', 'drinks', 'other']
export const MIN_GUESTS = 1
export const MAX_GUESTS = 200

export function clampGuests(value: number): number {
  if (!Number.isFinite(value)) return MIN_GUESTS
  return Math.min(MAX_GUESTS, Math.max(MIN_GUESTS, Math.round(value)))
}

/** The text in the app's language; Hebrew only for `he`. */
export function localized(text: Localized | null | undefined, language: string): string {
  if (!text) return ''
  return language.startsWith('he') ? text.he : text.en
}

export interface CourseGroup {
  /** null holds the dishes without a course. */
  course: Course | null
  dishes: EventDish[]
}

/**
 * The event's course slots in their order, each with its dishes, even when
 * empty; then courses that only dishes name, in menu order; then dishes
 * without a course, if any.
 */
export function groupByCourse(courses: Course[], dishes: EventDish[]): CourseGroup[] {
  const order = [...courses]
  for (const course of COURSES) {
    if (!order.includes(course) && dishes.some((d) => d.course === course)) order.push(course)
  }
  const sorted = [...dishes].sort((a, b) => a.position - b.position || a.id - b.id)
  const groups: CourseGroup[] = order.map((course) => ({ course, dishes: sorted.filter((d) => d.course === course) }))
  const loose = sorted.filter((d) => !d.course)
  if (loose.length) groups.push({ course: null, dishes: loose })
  return groups
}

export type KosherNotice =
  | { kind: 'conflict' }
  | { kind: 'unknown'; count: number }
  | { kind: 'againstExpect'; count: number }

/**
 * What the page warns about, most serious first. Only meat with dairy (or a
 * mixed dish) is a conflict; unknown dishes are named as unchecked, never
 * treated as parve.
 */
export function kosherNotices(check: KosherCheck | undefined): KosherNotice[] {
  if (!check) return []
  const out: KosherNotice[] = []
  if (check.conflict) out.push({ kind: 'conflict' })
  if (check.against_expect.length) out.push({ kind: 'againstExpect', count: check.against_expect.length })
  if (check.unknown.length) out.push({ kind: 'unknown', count: check.unknown.length })
  return out
}

/** The dishes behind a conflict, to mark on the menu. */
export function conflictingDishes(check: KosherCheck | undefined): Set<number> {
  if (!check?.conflict) return new Set()
  return new Set([...check.mixed, ...(check.meat.length && check.dairy.length ? [...check.meat, ...check.dairy] : [])])
}
