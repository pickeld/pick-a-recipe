import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import {
  ingredientInputs, ingredientRows, ingredientText, rowsToText, schemaIngredients, schemaSteps, stepInputs, textToRows,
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

describe('stored rows that look like headings', () => {
  const steps = [
    [{ text: '## Dough Mix flour and water.', section: '' }, { text: 'Knead.', section: '' }],
    [{ text: '##', section: '' }, { text: 'Bake.', section: '' }],
    [{ text: '##vegan', section: '' }, { text: 'Serve.', section: '' }],
    [{ text: 'מערבבים.', section: 'בצק' }, { text: '## בצק', section: 'בצק' }, { text: 'אופים.', section: '' }],
    [{ text: '\\## already escaped', section: '' }, { text: '\\plain backslash', section: '' }],
  ]

  it('round-trips steps that start with ##', () => {
    for (const rows of steps) assert.deepEqual(textToRows(rowsToText(rows)), rows)
    assert.equal(rowsToText(steps[0]), '\\## Dough Mix flour and water.\nKnead.')
    assert.deepEqual(stepInputs(rowsToText(steps[0])), ['## Dough Mix flour and water.', 'Knead.'])
  })

  it('round-trips ingredient rows ending in a colon', () => {
    const cases = [
      [{ text: 'For the sauce:', section: '' }, { text: '1 onion', section: '' }],
      [{ text: '1 tsp salt', section: '' }, { text: 'להגשה:', section: '' }, { text: 'פטרוזיליה', section: '' }],
      [{ text: 'Note:', section: 'Sauce' }, { text: '1 onion', section: 'Sauce' }, { text: 'Garnish:', section: '' }],
      [{ text: '## Dough 500 g flour', section: '' }, { text: '\\Sauce:', section: '' }, { text: 'x', section: '' }],
    ]
    for (const rows of cases) assert.deepEqual(ingredientRows(ingredientText(rows)), rows)
    assert.equal(ingredientText(cases[0]), '\\For the sauce:\n1 onion')
    assert.deepEqual(ingredientInputs(ingredientText(cases[0])), ['For the sauce:', '1 onion'])
  })

  it('writes plain lines when no row needs escaping', () => {
    const rows = [{ text: '1 onion', section: '' }, { text: 'Garnish:', section: '' }]
    assert.equal(ingredientText(rows), '1 onion\nGarnish:')
    assert.equal(rowsToText([{ text: 'Mix the following:', section: '' }, { text: 'flour', section: '' }]), 'Mix the following:\nflour')
  })

  it('still reads typed headings', () => {
    assert.deepEqual(ingredientRows('1 tsp salt\nSauce:\n1 onion\n2 tomatoes'), [
      { text: '1 tsp salt', section: '' },
      { text: '1 onion', section: 'Sauce' },
      { text: '2 tomatoes', section: 'Sauce' },
    ])
    assert.deepEqual(ingredientRows('1 onion\nGarnish:'), [
      { text: '1 onion', section: '' },
      { text: 'Garnish:', section: '' },
    ])
    assert.deepEqual(ingredientRows('## Sauce\n1 onion\nGarnish:\n## Dough\nflour'), [
      { text: '1 onion', section: 'Sauce' },
      { text: 'Garnish:', section: 'Sauce' },
      { text: 'flour', section: 'Dough' },
    ])
  })
})

describe('structured ingredients over the base draft', () => {
  const base = [
    { food: 'onion', quantity: '1', unit: '', notes: 'chopped', raw: '1 onion, chopped', section: '' },
    { food: 'tomatoes', quantity: '800', unit: 'g', notes: '', raw: '800 g tomatoes', section: '' },
    { food: 'basil', quantity: '', unit: '', notes: '', raw: '', section: 'Garnish' },
  ]
  const text = ingredientText(base.map((i) => ({ text: i.raw || i.food, section: i.section })))

  it('keeps base untouched when only blank lines or spacing change', () => {
    assert.equal(schemaIngredients(text, base), base)
    assert.equal(schemaIngredients(`${text}\n\n`, base), base)
    assert.equal(schemaIngredients(`  ${text.replace('800 g', '800  g')}\n`, base), base)
  })

  it('re-parses only changed and new lines', () => {
    const edited = text.replace('800 g tomatoes', '400 g tomatoes') + '\nsalt'
    assert.deepEqual(schemaIngredients(edited, base), [
      base[0],
      { food: '', quantity: '', unit: '', notes: '', raw: '400 g tomatoes', section: '' },
      base[2],
      { food: '', quantity: '', unit: '', notes: '', raw: 'salt', section: 'Garnish' },
    ])
  })

  it('treats a line moved to another section as changed', () => {
    const moved = '1 onion, chopped\n## Garnish\n800 g tomatoes\nbasil'
    assert.deepEqual(schemaIngredients(moved, base), [
      base[0],
      { food: '', quantity: '', unit: '', notes: '', raw: '800 g tomatoes', section: 'Garnish' },
      base[2],
    ])
  })

  it('lets the server parse plain lines when there is no structured base', () => {
    assert.deepEqual(schemaIngredients('1 onion\n2 tomatoes\n', []), [])
  })
})

describe('colon headings with an amount', () => {
  it('reads "2 cups flour:" as an ingredient, like the server', () => {
    assert.deepEqual(textToRows('2 cups flour:\n1 tsp salt', true), [
      { text: '2 cups flour:', section: '' },
      { text: '1 tsp salt', section: '' },
    ])
    assert.deepEqual(textToRows('For the sauce:\n1 onion', true), [{ text: '1 onion', section: 'For the sauce' }])
  })

  it('round-trips a stored "2 cups flour:" row without escaping it', () => {
    const rows = [
      { text: '2 cups flour:', section: '' },
      { text: '1 tsp salt', section: '' },
    ]
    const text = rowsToText(rows, true)
    assert.equal(text, '2 cups flour:\n1 tsp salt')
    assert.deepEqual(textToRows(text, true), rows)
  })
})
