import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { addIngredient, addSection, groupIngredients, NEW_SECTION_TITLE, renameSection } from './ingredient-sections.ts'
import { emitSteps, stepsFrom } from './step-sections.ts'

describe('step sections', () => {
  it('reads strings, flat steps and HowToSection groups into one shape', () => {
    const rows = stepsFrom([
      'Preheat.',
      { '@type': 'HowToStep', text: 'Chop.', section: 'Sauce' },
      { '@type': 'HowToSection', name: 'Assemble', itemListElement: [{ '@type': 'HowToStep', text: 'Layer.' }, 'Bake.'] },
      { text: 'Serve.' },
    ])
    assert.deepEqual(rows, [
      { text: 'Preheat.', section: '' },
      { text: 'Chop.', section: 'Sauce' },
      { text: 'Layer.', section: 'Assemble' },
      { text: 'Bake.', section: 'Assemble' },
      { text: 'Serve.', section: '' },
    ])
    assert.deepEqual(stepsFrom(undefined), [])
  })

  it('keeps empty and untrimmed rows for the edit form', () => {
    assert.deepEqual(stepsFrom([{ '@type': 'HowToStep', text: 'Boil ' }, { '@type': 'HowToStep', text: '' }]), [
      { text: 'Boil ', section: '' },
      { text: '', section: '' },
    ])
  })

  it('omits the section key when a step has none', () => {
    assert.deepEqual(emitSteps([{ text: 'A', section: '' }, { text: 'B', section: 'Sauce' }]), [
      { '@type': 'HowToStep', text: 'A' },
      { '@type': 'HowToStep', text: 'B', section: 'Sauce' },
    ])
  })

  it('round-trips through emit and read', () => {
    const rows = [{ text: 'A', section: '' }, { text: 'B', section: 'Sauce' }, { text: 'C', section: 'Sauce' }]
    assert.deepEqual(stepsFrom(emitSteps(rows)), rows)
  })

  it('adds a step to the last block, an empty one included', () => {
    const one = [{ text: 'Boil.', section: '' }]
    const two = addIngredient(one, { text: '', section: '' })
    assert.equal(two.length, 2)
    assert.equal(emitSteps(two).length, 2)
    const sectioned = addSection(two, { text: '', section: '' })
    assert.equal(sectioned.at(-1)?.section, NEW_SECTION_TITLE)
    assert.equal(addIngredient(sectioned, { text: '', section: '' }).at(-1)?.section, NEW_SECTION_TITLE)
  })

  it('groups contiguous runs and renames one run only', () => {
    const rows = stepsFrom([
      { '@type': 'HowToStep', text: 'A', section: 'Sauce' },
      { '@type': 'HowToStep', text: 'B', section: 'Assemble' },
      { '@type': 'HowToStep', text: 'C', section: 'Sauce' },
    ])
    assert.deepEqual(groupIngredients(rows).map((g) => [g.section, g.start, g.rows.length]), [
      ['Sauce', 0, 1], ['Assemble', 1, 1], ['Sauce', 2, 1],
    ])
    assert.deepEqual(renameSection(rows, 0, 1, 'Prepare the sauce ').map((r) => r.section), [
      'Prepare the sauce ', 'Assemble', 'Sauce',
    ])
  })
})
