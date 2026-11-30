// Ingredient blocks ("Sauce", "Marinade") are a flat `section` string on each
// row; rows of one block are contiguous, and a heading shows where it changes.

export interface Sectioned {
  section?: string
}

export interface SectionGroup<T> {
  section: string
  /** Index of the group's first row in the flat list */
  start: number
  rows: T[]
}

export const NEW_SECTION_TITLE = 'New section'

export function groupIngredients<T extends Sectioned>(items: T[]): SectionGroup<T>[] {
  const groups: SectionGroup<T>[] = []
  items.forEach((item, index) => {
    const section = item.section ?? ''
    const last = groups[groups.length - 1]
    if (last && last.section === section) last.rows.push(item)
    else groups.push({ section, start: index, rows: [item] })
  })
  return groups
}

export function renameSection<T extends Sectioned>(items: T[], start: number, length: number, title: string): T[] {
  return items.map((item, index) => (index >= start && index < start + length ? { ...item, section: title } : item))
}

/** A new row joins the block of the last row. */
export function addIngredient<T extends Sectioned>(items: T[], empty: T): T[] {
  const section = items[items.length - 1]?.section ?? ''
  return [...items, { ...empty, section }]
}

/** A new block gets a title no other block uses, so it never merges into its neighbour. */
export function addSection<T extends Sectioned>(items: T[], empty: T, title = NEW_SECTION_TITLE): T[] {
  const taken = new Set(items.map((item) => item.section ?? ''))
  let unique = title
  for (let n = 2; taken.has(unique); n++) unique = `${title} ${n}`
  return [...items, { ...empty, section: unique }]
}
