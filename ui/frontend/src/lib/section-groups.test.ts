import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  addGroup, addRow, groupRows, idsFromSections, reconcileIds, removeRow, renameGroup, showsHeading,
} from './section-groups.ts'
import { emitSteps } from './step-sections.ts'

const row = (text: string, section = '') => ({ text, section })
const empty = row('')
const view = (rows: { text: string; section: string }[], ids: number[]) =>
  groupRows(rows, ids).map((g) => ({ id: g.id, section: g.section, heading: showsHeading(g), texts: g.rows.map((r) => r.text) }))

describe('section groups', () => {
  it('starts from adjacent sections, with no heading for a plain list', () => {
    const plain = [row('Boil.'), row('Serve.')]
    assert.deepEqual(idsFromSections(plain), [0, 0])
    assert.deepEqual(view(plain, idsFromSections(plain)), [{ id: 0, section: '', heading: false, texts: ['Boil.', 'Serve.'] }])
    const sectioned = [row('Chop.', 'Sauce'), row('Simmer.', 'Sauce'), row('Serve.')]
    assert.deepEqual(idsFromSections(sectioned), [1, 1, 2])
    assert.deepEqual(view(sectioned, idsFromSections(sectioned)).map((g) => g.heading), [true, true])
  })

  it('keeps a new group and its heading while its name is cleared', () => {
    let state = { rows: [row('Boil.')], ids: [0] }
    state = addGroup(state, empty)
    assert.deepEqual(state.ids, [0, 1])
    const rows = renameGroup(state.rows, state.ids, 1, '')
    const ids = reconcileIds(rows, state.ids)
    assert.deepEqual(view(rows, ids), [
      { id: 0, section: '', heading: false, texts: ['Boil.'] },
      { id: 1, section: '', heading: true, texts: [''] },
    ])
  })

  it('keeps a first group heading when its name is cleared', () => {
    const start = [row('Chop.', 'Sauce')]
    const ids = idsFromSections(start)
    const rows = renameGroup(start, ids, 1, '')
    assert.deepEqual(view(rows, reconcileIds(rows, ids)), [{ id: 1, section: '', heading: true, texts: ['Chop.'] }])
  })

  it('does not merge groups whose names match while typing', () => {
    const start = [row('Chop.', 'Sauce'), row('Brush.', 'Glaze')]
    let ids = idsFromSections(start)
    let rows = start
    for (const typed of ['S', 'Sauce', 'Sauce ', 'Sauce glaze']) {
      rows = renameGroup(rows, ids, 2, typed)
      ids = reconcileIds(rows, ids)
    }
    assert.deepEqual(view(rows, ids), [
      { id: 1, section: 'Sauce', heading: true, texts: ['Chop.'] },
      { id: 2, section: 'Sauce glaze', heading: true, texts: ['Brush.'] },
    ])
  })

  it('adds rows to the last group and removes them', () => {
    let state = { rows: [row('Chop.', 'Sauce')], ids: [1] }
    state = addRow(state, empty)
    assert.deepEqual(state, { rows: [row('Chop.', 'Sauce'), row('', 'Sauce')], ids: [1, 1] })
    state = removeRow(state, 0, empty)
    assert.deepEqual(state, { rows: [row('', 'Sauce')], ids: [1] })
    assert.deepEqual(removeRow(state, 0, empty), { rows: [empty], ids: [0] })
    assert.deepEqual(addRow({ rows: [], ids: [] }, empty), { rows: [empty], ids: [0] })
  })

  it('gives rows replaced from outside fresh ids', () => {
    const rows = [row('A'), row('B', 'Sauce'), row('C', 'Sauce')]
    assert.deepEqual(reconcileIds(rows, [0, 1]), [0, 1, 1])
    assert.deepEqual(reconcileIds(rows, [0, 1, 2]), [0, 1, 2])
    assert.deepEqual(reconcileIds(rows, [0, 0, 1]), [0, 1, 1])
    assert.deepEqual(reconcileIds([row('A', 'Sauce')], [0]), [1])
  })

  it('emits the same steps as before for recipes without sections', () => {
    let state = { rows: [row('Boil.'), row('Serve.')], ids: [0, 0] }
    state = addRow(state, empty)
    assert.deepEqual(emitSteps(state.rows), [
      { '@type': 'HowToStep', text: 'Boil.' },
      { '@type': 'HowToStep', text: 'Serve.' },
      { '@type': 'HowToStep', text: '' },
    ])
    assert.ok(state.rows.every((r) => !('id' in r)))
  })
})
