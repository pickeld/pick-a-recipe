// The kitchen editor edits ingredients and steps as one line each. A line
// "## Heading" starts a section that runs until the next heading; a bare "##"
// ends it. Text without headings reads and writes exactly as plain lines.
// A stored row that would read back as a heading is written with a leading
// backslash ("\## Dough"), so only lines the user types create sections.
//
// "Sauce:" lines are not headings here. The server guesses those for imported
// plain lines, so the editor sends any line ending in ":" as an explicit row,
// which the server stores as typed instead of guessing again.

export interface TextRow {
  text: string
  section: string
}

const HEADING = /^##(?!#)\s*(.*)$/

/** A line that reads as a heading, or an escaped one. */
function headingShaped(line: string): boolean {
  return HEADING.test(line) || (line.startsWith('\\') && headingShaped(line.slice(1)))
}

export function rowsToText(rows: { text: string; section?: string }[]): string {
  const lines: string[] = []
  let current = ''
  for (const row of rows) {
    const section = row.section ?? ''
    if (section !== current) {
      lines.push(section ? `## ${section}` : '##')
      current = section
    }
    const line = row.text.trim()
    lines.push(headingShaped(line) ? `\\${line}` : row.text)
  }
  return lines.join('\n')
}

export function textToRows(text: string): TextRow[] {
  const rows: TextRow[] = []
  let section = ''
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    if (!line) continue
    if (line.startsWith('\\') && headingShaped(line.slice(1))) {
      rows.push({ text: line.slice(1), section })
      continue
    }
    const heading = HEADING.exec(line)
    if (heading) section = heading[1].replace(/\s+/g, ' ').trim()
    else rows.push({ text: line, section })
  }
  return rows
}

export const ingredientRows = (text: string) => textToRows(text)
export const ingredientText = (rows: { text: string; section?: string }[]) => rowsToText(rows)

export const hasSections = (rows: { section?: string }[]) => rows.some((row) => row.section)

/** Rows the server must store as typed: sectioned, or with a line it could read as a "Title:" heading. */
const needsExplicitRows = (rows: TextRow[]) => hasSections(rows) || rows.some((row) => row.text.trim().endsWith(':'))

// Payloads for the kitchen API. Plain recipes send the plain lines the editor
// always sent; otherwise every line goes with its section.

export function ingredientInputs(text: string): (string | { raw: string; section: string })[] {
  const rows = ingredientRows(text)
  return needsExplicitRows(rows) ? rows.map((r) => ({ raw: r.text, section: r.section })) : rows.map((r) => r.text)
}

export function stepInputs(text: string): (string | TextRow)[] {
  const rows = textToRows(text)
  return hasSections(rows) ? rows : rows.map((r) => r.text)
}

export interface SchemaIngredient {
  food?: string
  quantity?: string
  unit?: string
  notes?: string
  raw?: string
  section?: string
}

/** The editor line for a structured ingredient. */
export const ingredientLine = (i: SchemaIngredient) =>
  i.raw || [i.quantity, i.unit, i.food, i.notes].filter(Boolean).join(' ')

const tidy = (s: string | undefined) => (s ?? '').replace(/\s+/g, ' ').trim()

/**
 * Structured Schema.org rows for the edited ingredient text over ``base`` (the
 * structured rows the editor opened with). Unchanged text keeps ``base`` as is.
 * Otherwise a line whose text and section match a base row keeps that row (its
 * food/quantity/unit split); changed and new lines go out as bare rows for the
 * server to parse. Without base rows, headings or ":" lines it returns [] so
 * the server parses the recipeIngredient lines, as before.
 */
export function schemaIngredients<T extends SchemaIngredient>(text: string, base: T[] = []) {
  const rows = ingredientRows(text)
  const baseRows = base
    .map((item) => ({ item, text: tidy(ingredientLine(item)), section: tidy(item.section) }))
    .filter((r) => r.text)
  const same = (a: { text: string; section: string }, b: { text: string; section: string }) =>
    tidy(a.text) === b.text && tidy(a.section) === b.section
  if (baseRows.length && rows.length === baseRows.length && rows.every((r, i) => same(r, baseRows[i]))) {
    return base
  }
  if (!baseRows.length && !needsExplicitRows(rows)) return []
  const unused = [...baseRows]
  return rows.map((r) => {
    const match = unused.findIndex((b) => same(r, b))
    if (match >= 0) return unused.splice(match, 1)[0].item
    return { food: '', quantity: '', unit: '', notes: '', raw: r.text, section: r.section }
  })
}

export function schemaSteps(text: string): { text: string; section?: string }[] {
  return textToRows(text).map(({ text: step, section }) => (section ? { text: step, section } : { text: step }))
}
