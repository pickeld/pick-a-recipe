// The kitchen editor edits ingredients and steps as one line each. A line
// "## Heading" starts a section that runs until the next heading; a bare "##"
// ends it. Text without headings reads and writes exactly as plain lines.

export interface TextRow {
  text: string
  section: string
}

const HEADING = /^##(?!#)\s*(.*)$/

export function rowsToText(rows: { text: string; section?: string }[]): string {
  const lines: string[] = []
  let current = ''
  for (const row of rows) {
    const section = row.section ?? ''
    if (section !== current) {
      lines.push(section ? `## ${section}` : '##')
      current = section
    }
    lines.push(row.text)
  }
  return lines.join('\n')
}

/**
 * ``colonHeadings`` also reads "Sauce:" as a heading, as the server does for
 * ingredient lines. Steps leave it off: "Mix the following:" is a step.
 */
export function textToRows(text: string, colonHeadings = false): TextRow[] {
  const rows: TextRow[] = []
  let section = ''
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    if (!line) continue
    const heading = HEADING.exec(line)
    if (heading) {
      section = heading[1].replace(/\s+/g, ' ').trim()
      continue
    }
    if (colonHeadings && line.length > 1 && line.endsWith(':')) {
      section = line.slice(0, -1).replace(/\s+/g, ' ').trim()
      continue
    }
    rows.push({ text: line, section })
  }
  return rows
}

export const ingredientRows = (text: string) => textToRows(text, true)

export const hasSections = (rows: { section?: string }[]) => rows.some((row) => row.section)

// Payloads for the kitchen API. Without headings they are the plain lines the
// editor always sent; with headings every line carries its section.

export function ingredientInputs(text: string): (string | { raw: string; section: string })[] {
  const rows = ingredientRows(text)
  return hasSections(rows) ? rows.map((r) => ({ raw: r.text, section: r.section })) : rows.map((r) => r.text)
}

export function stepInputs(text: string): (string | TextRow)[] {
  const rows = textToRows(text)
  return hasSections(rows) ? rows : rows.map((r) => r.text)
}

/** Structured Schema.org rows only when headings exist; [] lets the server parse recipeIngredient lines. */
export function schemaIngredients(text: string) {
  const rows = ingredientRows(text)
  if (!hasSections(rows)) return []
  return rows.map((r) => ({ food: '', quantity: '', unit: '', notes: '', raw: r.text, section: r.section }))
}

export function schemaSteps(text: string): { text: string; section?: string }[] {
  return textToRows(text).map(({ text: step, section }) => (section ? { text: step, section } : { text: step }))
}
