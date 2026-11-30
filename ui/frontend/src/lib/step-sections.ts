// Step blocks ("Prepare the sauce", "Marinate") are a flat `section` string on
// each HowToStep, like ingredient sections. Legacy Schema.org HowToSection groups
// are read into the same flat shape. Grouping and editing reuse
// ingredient-sections.ts.

import type { HowToStep, Instruction } from '../types.ts'

export interface StepRow {
  text: string
  section: string
}

/** Any step shape we receive: a string, a HowToStep (with or without @type) or a HowToSection. */
export type StepLike = Instruction | { text: string; section?: string }

export function stepsFrom(instructions: StepLike[] | null | undefined): StepRow[] {
  const rows: StepRow[] = []
  for (const inst of instructions ?? []) {
    if (typeof inst === 'string') {
      rows.push({ text: inst, section: '' })
    } else if ('@type' in inst && inst['@type'] === 'HowToSection') {
      const section = inst.name ?? ''
      for (const step of inst.itemListElement ?? []) {
        rows.push({ text: typeof step === 'string' ? step : (step.text ?? ''), section })
      }
    } else {
      const step = inst as { text?: string; section?: string }
      rows.push({ text: step.text ?? '', section: step.section ?? '' })
    }
  }
  return rows
}

/** The "section" key is left out when empty, so unsectioned steps keep their old shape. */
export function emitSteps(rows: StepRow[]): HowToStep[] {
  return rows.map(({ text, section }) =>
    section ? { '@type': 'HowToStep', text, section } : { '@type': 'HowToStep', text },
  )
}
