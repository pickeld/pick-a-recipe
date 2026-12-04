import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { describe, it } from 'node:test'

import en from '../locales/en.ts'
import he from '../locales/he.ts'
import { stageMessageKey, stageMessageText } from './stage-message.ts'

const source = (path: string) => readFileSync(new URL(`../../../../${path}`, import.meta.url), 'utf8')

const lookup = (messages: unknown, key: string) =>
  key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages)

// A stand-in for i18next's {{name}} interpolation.
const translator = (messages: unknown) => (key: string, params: Record<string, string> = {}) => {
  const text = lookup(messages, key)
  if (typeof text !== 'string') throw new Error(`missing ${key}`)
  return text.replace(/\{\{(\w+)\}\}/g, (_, name: string) => params[name] ?? `{{${name}}}`)
}

// Python string literals in a piece of source; an f-string's {expr} becomes a sample value.
function literals(code: string): string[] {
  return [...code.matchAll(/(f?)(['"])((?:\\.|(?!\2)[^\\])*)\2/g)].map(([, f, , body]) =>
    (f ? body.replace(/\{[^}]*\}/g, 'Sample value') : body).replace(/\\(['"\\])/g, '$1'),
  )
}

/** Every stage message the server can set, read from the code that sets it. */
function serverMessages(): string[] {
  const pipeline = source('pipeline.py')
  const calls = [...pipeline.matchAll(/reporter\.update\(\s*(['"])\w+\1\s*,\s*([\s\S]*?),\s*\d+\s*[,)]/g)]
  // Every call must be read, so a new shape of call cannot slip past this test.
  assert.equal(calls.length, pipeline.split('reporter.update(').length - 1, 'a reporter.update call was not parsed')
  const fromPipeline = calls.flatMap(([, , message]) => literals(message))
  const fromJobs = ['ui/job_manager.py', 'ui/database.py'].flatMap((path) =>
    [...source(path).matchAll(/stage_message\s*=\s*(['"])((?:(?!\1).)*)\1/g)].map(([, , message]) => message),
  )
  // update_progress(job_id, '<stage>', <message>, <percent>...) in the job manager and the upload worker.
  const fromProgress = ['ui/job_manager.py', 'ui/app.py'].flatMap((path) => {
    const code = source(path)
    const progress = [...code.matchAll(/update_progress\(\s*[\w[\]'".]+\s*,\s*(['"])\w+\1\s*,\s*([\s\S]*?),\s*\d+\s*[,)]/g)]
    // The other calls pass a stage variable through: app.py's pipeline Reporter, or the def itself.
    const passThrough = code.match(/update_progress\(\s*(self\s*,|job_id\s*,\s*stage\s*,)/g) ?? []
    assert.equal(progress.length + passThrough.length, code.split('update_progress(').length - 1, `${path}: an update_progress call was not parsed`)
    return progress.flatMap(([, , message]) => literals(message))
  })
  // A message held in a variable first (start_job's queue position).
  const fromVariables = [...source('ui/job_manager.py').matchAll(/^\s*msg\s*=\s*(.+)$/gm)].flatMap(([, value]) => literals(value))
  // create_job's INSERT sets the first message in its VALUES.
  const fromInsert = [...source('ui/database.py').matchAll(/VALUES \(\?, \?, 'queued', 0, 'queued', '([^']+)'/g)].map(([, message]) => message)
  return [...new Set([...fromPipeline, ...fromJobs, ...fromProgress, ...fromVariables, ...fromInsert])]
}

describe('stage messages', () => {
  const messages = serverMessages()

  it('finds the server messages', () => {
    assert.ok(messages.length >= 35, `only ${messages.length} found`)
    assert.ok(messages.includes('Creating recipe with AI...'))
    assert.ok(messages.includes('Recovered; waiting to retry'))
    assert.ok(messages.includes('No image found'))
    for (const message of ['Waiting in queue...', 'Queued — starting soon...', 'Queued — position Sample value']) {
      assert.ok(messages.includes(message), `missing ${message}`)
    }
  })

  for (const message of messages) {
    it(`translates "${message}"`, () => {
      const found = stageMessageKey(message)
      assert.ok(found, 'no mapping: add it to lib/stage-message.ts and both locales')
      // English reproduces the server's text, so the mapping and the locale agree.
      assert.equal(stageMessageText(message, translator(en)), message)
      const hebrew = stageMessageText(message, translator(he))
      assert.notEqual(hebrew, message)
      assert.match(hebrew, /[\u0590-\u05FF]/)
    })
  }

  it('fills in the dynamic parts', () => {
    const t = translator(he)
    assert.equal(stageMessageText('Video: Shakshuka in 5 minutes', t), 'סרטון: Shakshuka in 5 minutes')
    assert.equal(stageMessageText('Page: Pasta: the best', t), 'דף: Pasta: the best')
    assert.equal(stageMessageText('Recipe uploaded successfully to Library & Mealie!', t), 'המתכון הועלה בהצלחה! יעד: ספריית המתכונים ו־Mealie')
    assert.equal(stageMessageText('Uploading to no target...', t), 'מעלים את המתכון... יעד: ללא יעד')
    assert.equal(stageMessageText('Uploading to recipe manager...', t), 'מעלים את המתכון... יעד: מנהל המתכונים')
    assert.equal(stageMessageText('Uploaded to Library. Failed: mealie: 500', t), 'הועלה. יעד: ספריית המתכונים. נכשל: mealie: 500')
    assert.equal(stageMessageText('Queued — position 3', t), 'בתור — מקום 3')
    assert.equal(stageMessageText('Uploading to Mealie...', t), 'מעלים את המתכון... יעד: Mealie')
    assert.equal(
      stageMessageText('Uploaded to Mealie. Failed: tandoor: 500. Server error', t),
      'הועלה. יעד: Mealie. נכשל: tandoor: 500. Server error',
    )
    assert.equal(
      stageMessageText('Warning: Could not extract image: ffmpeg exited 1', t),
      'אזהרה: לא ניתן היה לחלץ תמונה: ffmpeg exited 1',
    )
  })

  it('shows an unknown message as the server sent it', () => {
    const t = translator(he)
    assert.equal(stageMessageText('Something new from the server', t), 'Something new from the server')
    assert.equal(stageMessageText('constructor', t), 'constructor')
    assert.equal(stageMessageKey('Video: '), null)
  })
})
