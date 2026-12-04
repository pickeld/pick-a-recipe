import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { findIngredient, ingredientScore, normalizeSpeech, parseCommand, parseCommands } from './voice-commands.ts'

const kind = (text: string) => parseCommand(text).kind

describe('normalizeSpeech', () => {
  it('drops case, punctuation and extra spaces', () => {
    assert.equal(normalizeSpeech('  Next,   STEP!! '), 'next step')
    assert.equal(normalizeSpeech('“Go on…”'), 'go on')
  })

  it('drops niqqud, cantillation and Hebrew punctuation', () => {
    assert.equal(normalizeSpeech('הַבָּא'), 'הבא')
    assert.equal(normalizeSpeech('עֲצֹר טַיְמֶר'), 'עצר טימר')
    assert.equal(normalizeSpeech('שָׁלוֹם׃'), 'שלום')
    assert.equal(normalizeSpeech('ק״ג'), 'ק ג')
    assert.equal(normalizeSpeech('השלב־הבא'), 'השלב הבא')
  })

  it('splits presentation forms and Latin accents', () => {
    assert.equal(normalizeSpeech('שׁמן'), 'שמן')
    assert.equal(normalizeSpeech('Crème Fraîche'), 'creme fraiche')
  })
})

describe('parseCommand', () => {
  it('reads every English phrase', () => {
    for (const text of ['next', 'Next step.', 'continue', 'go on']) assert.equal(kind(text), 'next', text)
    for (const text of ['back', 'previous', 'Go back!']) assert.equal(kind(text), 'back', text)
    for (const text of ['repeat', 'again', 'say again', 'What?']) assert.equal(kind(text), 'repeat', text)
    for (const text of ['start timer', 'Start the timer', 'set timer']) assert.equal(kind(text), 'startTimer', text)
    for (const text of ['stop timer', 'Pause timer.']) assert.equal(kind(text), 'stopTimer', text)
    for (const text of ['stop', 'Quiet!', 'silence']) assert.equal(kind(text), 'stop', text)
  })

  it('reads every Hebrew phrase, with or without niqqud', () => {
    for (const text of ['הבא', 'הלאה', 'השלב הבא', 'הַמְשֵׁךְ']) assert.equal(kind(text), 'next', text)
    for (const text of ['אחורה', 'הקודם', 'הַשָּׁלָב הַקּוֹדֵם', 'חזור אחורה']) assert.equal(kind(text), 'back', text)
    for (const text of ['חזור', 'שוב', 'עוד פעם', 'מה?']) assert.equal(kind(text), 'repeat', text)
    for (const text of ['הפעל טיימר', 'התחל טיימר', 'טיימר']) assert.equal(kind(text), 'startTimer', text)
    for (const text of ['עצור טיימר', 'הפסק טיימר']) assert.equal(kind(text), 'stopTimer', text)
    for (const text of ['די', 'שקט!', 'עצור']) assert.equal(kind(text), 'stop', text)
  })

  it('lets "stop timer" win over "stop", and "go back" over "back"', () => {
    assert.equal(kind('Stop timer'), 'stopTimer')
    assert.equal(kind('עצור, טיימר'), 'stopTimer')
    assert.equal(kind('Stop.'), 'stop')
    assert.equal(kind('חזור אחורה'), 'back')
    assert.equal(kind('חזור'), 'repeat')
  })

  it('accepts either language whatever the recipe is in, and a polite word', () => {
    assert.equal(kind('next please'), 'next')
    assert.equal(kind('please repeat'), 'repeat')
    assert.equal(kind('הבא בבקשה'), 'next')
  })

  it('reads how much and how many, with filler around the ingredient', () => {
    assert.deepEqual(parseCommand('How much flour?'), { kind: 'howMuch', query: 'flour' })
    assert.deepEqual(parseCommand('how many eggs do I need'), { kind: 'howMuch', query: 'eggs' })
    assert.deepEqual(parseCommand('How much of the olive oil'), { kind: 'howMuch', query: 'olive oil' })
    assert.deepEqual(parseCommand('כמה קֶמַח צריך?'), { kind: 'howMuch', query: 'קמח' })
    assert.deepEqual(parseCommand('כמה שמן זית'), { kind: 'howMuch', query: 'שמן זית' })
  })

  it('reads anything else as unknown', () => {
    for (const text of ['', '   ', '?!', 'how much', 'כמה', 'nexting', 'next next', 'stop the music', 'what time is it', 'בוקר טוב']) {
      assert.equal(kind(text), 'unknown', text)
    }
  })

  it('takes the first alternative that is a command', () => {
    assert.equal(parseCommands(['necks', 'next']).kind, 'next')
    assert.equal(parseCommands(['necks', 'nix']).kind, 'unknown')
    assert.equal(parseCommands([]).kind, 'unknown')
  })
})

describe('ingredient matching', () => {
  const ingredients = [
    { food: 'all-purpose flour', raw: '2 cups all-purpose flour' },
    { food: 'eggplant', raw: '1 eggplant' },
    { food: 'eggs', raw: '3 eggs' },
    { food: 'extra virgin olive oil', raw: '2 tbsp extra virgin olive oil' },
    { food: 'boneless chicken thigh', raw: '500 g boneless chicken thigh' },
    { food: 'brown sugar', raw: '1/2 cup brown sugar' },
    { food: 'sugar', raw: '1 cup sugar' },
    { food: '', raw: 'a pinch of salt' },
  ]
  const hebrew = [
    { food: 'קמח', raw: '2 כוסות קמח' },
    { food: 'שמן זית', raw: '3 כפות שמן זית' },
    { food: 'בצל', raw: 'בצל אחד' },
    { food: 'סוכר', raw: 'כוס סוכר' },
  ]
  const find = (query: string, list = ingredients) => findIngredient(query, list)?.food ?? null

  it('prefers an exact match over one that contains it', () => {
    assert.equal(find('sugar'), 'sugar')
    assert.equal(find('Brown Sugar'), 'brown sugar')
    assert.equal(find('eggs'), 'eggs')
  })

  it('matches a name inside the query or the query inside a name, word by word', () => {
    assert.equal(find('flour'), 'all-purpose flour')
    assert.equal(find('olive oil'), 'extra virgin olive oil')
    assert.equal(find('egg'), 'eggs')
    assert.equal(find('the chopped eggplant'), 'eggplant')
  })

  it('falls back to half the words shared, plurals included', () => {
    assert.equal(find('chicken thighs'), 'boneless chicken thigh')
    assert.equal(ingredientScore('chicken thighs', 'boneless chicken thigh'), 2)
    assert.equal(find('chicken thigh fillets'), 'boneless chicken thigh')
    assert.equal(ingredientScore('chicken thigh fillets', 'boneless chicken thigh'), 1)
    assert.equal(ingredientScore('chicken breast', 'boneless chicken thigh skin'), 0)
  })

  it('matches the whole line when there is no food name', () => {
    assert.equal(findIngredient('salt', ingredients)?.raw, 'a pinch of salt')
  })

  it('matches Hebrew with niqqud and a prefix letter', () => {
    assert.equal(find('קֶמַח', hebrew), 'קמח')
    assert.equal(find('הקמח', hebrew), 'קמח')
    assert.equal(find('שמן', hebrew), 'שמן זית')
    assert.equal(find('והסוכר', hebrew), 'סוכר')
  })

  it('matches a Hebrew food that starts with a prefix letter, said with a prefix', () => {
    const foods = [
      { food: 'מלח', raw: '1 כפית מלח' },
      { food: 'שמן זית', raw: '3 כפות שמן זית' },
      { food: 'בצל', raw: 'בצל אחד' },
    ]
    for (const [query, food] of [['מלח', 'מלח'], ['המלח', 'מלח'], ['מהמלח', 'מלח'], ['מהשמן', 'שמן זית'], ['מהבצל', 'בצל'], ['והבצל', 'בצל']]) {
      assert.equal(find(query, foods), food, query)
    }
    assert.deepEqual(parseCommand('כמה מהמלח'), { kind: 'howMuch', query: 'מהמלח' })
    assert.equal(findIngredient('מהמלח', [{ food: '', raw: '1 כפית מלח' }])?.raw, '1 כפית מלח')
  })

  it('treats a plural as its singular when the singular ends in e', () => {
    const fruit = [
      { food: 'apple', raw: '1 apple, grated' },
      { food: 'olive', raw: '10 olives' },
      { food: 'tomato', raw: '2 tomatoes' },
    ]
    assert.equal(find('apples', fruit), 'apple')
    assert.equal(find('olives', fruit), 'olive')
    assert.equal(find('tomatoes', fruit), 'tomato')
    assert.equal(findIngredient('apples', [{ food: '', raw: '1 apple, grated' }])?.raw, '1 apple, grated')
  })

  it('finds nothing for an unknown ingredient', () => {
    assert.equal(find('saffron'), null)
    assert.equal(find('גבינה', hebrew), null)
    assert.equal(find(''), null)
  })
})
