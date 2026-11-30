// The kitchen editor edits ingredients and steps as one line each. A line
// "## Heading" starts a section that runs until the next heading; a bare "##"
// ends it. Text without headings reads and writes exactly as plain lines.
// A stored row that would read back as a heading is written with a leading
// backslash ("\## Dough"), so only lines the user types create sections.

export interface TextRow {
  text: string
  section: string
}

const HEADING = /^##(?!#)\s*(.*)$/

// "2 cups flour:" starts with an amount, so it is an ingredient, as on the server.
const isColonHeading = (line: string) =>
  line.length > 1 && line.endsWith(':') && !/^[\d½¼¾⅓⅔⅛⅜⅝⅞]/.test(line)

/** A line that is a heading, or an escaped one, on its own (before looking at the next line). */
function headingShaped(line: string, colonHeadings: boolean): boolean {
  if (HEADING.test(line) || (colonHeadings && isColonHeading(line))) return true
  return line.startsWith('\\') && headingShaped(line.slice(1), colonHeadings)
}

const unescape = (line: string, colonHeadings: boolean) =>
  line.startsWith('\\') && headingShaped(line.slice(1), colonHeadings) ? line.slice(1) : null

/**
 * ``colonHeadings`` also reads "Sauce:" as a heading, as the server does for
 * ingredient lines, but only when rows follow it: "Garnish:" at the end of a
 * block stays an ingredient. Steps leave it off: "Mix the following:" is a step.
 */
export function rowsToText(rows: { text: string; section?: string }[], colonHeadings = false): string {
  const lines: string[] = []
  let current = ''
  rows.forEach((row, index) => {
    const section = row.section ?? ''
    if (section !== current) {
      lines.push(section ? `## ${section}` : '##')
      current = section
    }
    const line = row.text.trim()
    const next = rows[index + 1]
    const rowFollows = next !== undefined && (next.section ?? '') === section
    const escape = line.startsWith('\\')
      ? headingShaped(line.slice(1), colonHeadings)
      : HEADING.test(line) || (colonHeadings && rowFollows && isColonHeading(line))
    lines.push(escape ? `\\${line}` : row.text)
  })
  return lines.join('\n')
}

type Token = { heading: string } | { colon: string } | { row: string }

export function textToRows(text: string, colonHeadings = false): TextRow[] {
  const tokens: Token[] = []
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    if (!line) continue
    const escaped = unescape(line, colonHeadings)
    if (escaped !== null) {
      tokens.push({ row: escaped })
      continue
    }
    const heading = HEADING.exec(line)
    if (heading) tokens.push({ heading: heading[1] })
    else if (colonHeadings && isColonHeading(line)) tokens.push({ colon: line })
    else tokens.push({ row: line })
  }
  const rows: TextRow[] = []
  let section = ''
  tokens.forEach((token, index) => {
    if ('heading' in token) {
      section = token.heading.replace(/\s+/g, ' ').trim()
    } else if ('colon' in token) {
      const next = tokens[index + 1]
      if (next && 'row' in next) section = token.colon.slice(0, -1).replace(/\s+/g, ' ').trim()
      else rows.push({ text: token.colon, section })
    } else {
      rows.push({ text: token.row, section })
    }
  })
  return rows
}

export const ingredientRows = (text: string) => textToRows(text, true)
export const ingredientText = (rows: { text: string; section?: string }[]) => rowsToText(rows, true)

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
 * server to parse. Without base rows or headings it returns [] so the server
 * parses the recipeIngredient lines, as before.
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
  if (!baseRows.length && !hasSections(rows)) return []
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
