import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  ingredientInputs, ingredientRows, rowsToText, schemaIngredients, schemaSteps, stepInputs, textToRows,
} from './section-text.ts'

describe('editor section text', () => {
  it('writes plain lines when nothing has a section', () => {
    const rows = [{ text: 'Boil the pasta.', section: '' }, { text: 'Serve.' }]
    assert.equal(rowsToText(rows), 'Boil the pasta.\nServe.')
    assert.equal(rowsToText([]), '')
  })

  it('reads and writes plain lines exactly as before', () => {
    const text = '  400 g pasta \n\n2 tbsp oil\n'
    assert.deepEqual(stepInputs(text), ['400 g pasta', '2 tbsp oil'])
    assert.deepEqual(ingredientInputs(text), ['400 g pasta', '2 tbsp oil'])
    assert.deepEqual(schemaSteps('Boil.\nServe.'), [{ text: 'Boil.' }, { text: 'Serve.' }])
    assert.deepEqual(schemaIngredients('1 onion\n2 tomatoes'), [])
  })

  it('round-trips sections, including an unsectioned step after a section', () => {
    const rows = [
      { text: 'Heat the oven.', section: '' },
      { text: 'Chop.', section: 'Sauce' },
      { text: 'Simmer.', section: 'Sauce' },
      { text: 'Layer.', section: 'Assemble' },
      { text: 'Serve.', section: '' },
    ]
    const text = rowsToText(rows)
    assert.equal(text, 'Heat the oven.\n## Sauce\nChop.\nSimmer.\n## Assemble\nLayer.\n##\nServe.')
    assert.deepEqual(textToRows(text), rows)
    assert.deepEqual(stepInputs(text), rows)
  })

  it('ends a section at a bare ##', () => {
    assert.deepEqual(textToRows('## Sauce\nChop.\n##   \nServe.'), [
      { text: 'Chop.', section: 'Sauce' },
      { text: 'Serve.', section: '' },
    ])
  })

  it('tidies headings and leaves ### lines as text', () => {
    assert.deepEqual(textToRows('##For   the sauce \nChop.\n### not a heading'), [
      { text: 'Chop.', section: 'For the sauce' },
      { text: '### not a heading', section: 'For the sauce' },
    ])
  })

  it('reads "Sauce:" as a heading for ingredients only', () => {
    assert.deepEqual(ingredientRows('1 tsp salt\nSauce:\n1 onion'), [
      { text: '1 tsp salt', section: '' },
      { text: '1 onion', section: 'Sauce' },
    ])
    assert.deepEqual(textToRows('Mix the following:\nflour'), [
      { text: 'Mix the following:', section: '' },
      { text: 'flour', section: '' },
    ])
  })

  it('sends every line with its section once headings exist', () => {
    const text = '1 tsp salt\n## Sauce\n1 onion'
    assert.deepEqual(ingredientInputs(text), [{ raw: '1 tsp salt', section: '' }, { raw: '1 onion', section: 'Sauce' }])
    assert.deepEqual(schemaIngredients(text), [
      { food: '', quantity: '', unit: '', notes: '', raw: '1 tsp salt', section: '' },
      { food: '', quantity: '', unit: '', notes: '', raw: '1 onion', section: 'Sauce' },
    ])
    assert.deepEqual(schemaSteps('## Sauce\nChop.\n##\nServe.'), [{ text: 'Chop.', section: 'Sauce' }, { text: 'Serve.' }])
  })
})
