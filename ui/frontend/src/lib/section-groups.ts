// Editor groups for flat sectioned rows (ingredients, steps). A group's identity
// is a local id per row, kept apart from the section text, so renaming a group
// never merges it into a neighbour with the same name or makes it vanish while
// its name is empty. The ids live in component state and are never emitted.

import { NEW_SECTION_TITLE, type Sectioned } from './ingredient-sections.ts'

export interface RowGroup<T> {
  id: number
  section: string
  /** Index of the group's first row in the flat list */
  start: number
  rows: T[]
}

export interface Grouped<T> {
  rows: T[]
  ids: number[]
}

/** Adjacent rows with the same section share an id. A leading unsectioned block is group 0. */
export function idsFromSections(rows: Sectioned[]): number[] {
  let id = 0
  return rows.map((row, index) => {
    const section = row.section ?? ''
    if (index === 0) id = section ? 1 : 0
    else if (section !== (rows[index - 1].section ?? '')) id += 1
    return id
  })
}

/** Keep ``ids`` while they still describe ``rows``; rows replaced from outside get fresh ids. */
export function reconcileIds(rows: Sectioned[], ids: number[]): number[] {
  if (ids.length !== rows.length) return idsFromSections(rows)
  for (let i = 1; i < rows.length; i++) {
    if (ids[i] < ids[i - 1]) return idsFromSections(rows)
    if (ids[i] === ids[i - 1] && (rows[i].section ?? '') !== (rows[i - 1].section ?? '')) return idsFromSections(rows)
  }
  if (ids[0] === 0 && rows.length && rows[0].section) return idsFromSections(rows)
  return ids
}

export function groupRows<T extends Sectioned>(rows: T[], ids: number[]): RowGroup<T>[] {
  const groups: RowGroup<T>[] = []
  rows.forEach((row, index) => {
    const last = groups[groups.length - 1]
    if (last && last.id === ids[index]) last.rows.push(row)
    else groups.push({ id: ids[index], section: row.section ?? '', start: index, rows: [row] })
  })
  return groups
}

/** Group 0 is the plain block before any section; every other group shows its heading, even when empty. */
export const showsHeading = (group: RowGroup<unknown>) => group.id !== 0 || group.section !== ''

export function renameGroup<T extends Sectioned>(rows: T[], ids: number[], id: number, title: string): T[] {
  return rows.map((row, index) => (ids[index] === id ? { ...row, section: title } : row))
}

/** A new row joins the last group. */
export function addRow<T extends Sectioned>({ rows, ids }: Grouped<T>, empty: T): Grouped<T> {
  const last = rows.length - 1
  return {
    rows: [...rows, { ...empty, section: last >= 0 ? (rows[last].section ?? '') : '' }],
    ids: [...ids, last >= 0 ? ids[last] : 0],
  }
}

/** A new group gets a fresh id and a title no other group uses. */
export function addGroup<T extends Sectioned>({ rows, ids }: Grouped<T>, empty: T, title = NEW_SECTION_TITLE): Grouped<T> {
  const taken = new Set(rows.map((row) => row.section ?? ''))
  let unique = title
  for (let n = 2; taken.has(unique); n++) unique = `${title} ${n}`
  return { rows: [...rows, { ...empty, section: unique }], ids: [...ids, Math.max(0, ...ids) + 1] }
}

/** Removing the last row leaves one empty row, as the form always shows one. */
export function removeRow<T extends Sectioned>({ rows, ids }: Grouped<T>, index: number, empty: T): Grouped<T> {
  const next = rows.filter((_, i) => i !== index)
  if (!next.length) return { rows: [{ ...empty, section: '' }], ids: [0] }
  return { rows: next, ids: ids.filter((_, i) => i !== index) }
}
