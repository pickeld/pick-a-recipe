import assert from 'node:assert/strict'
import { describe, it } from 'node:test'

import { ApiError } from './api.ts'
import { ASK_QUESTION_MAX, askAvailability, askFailure, askLanguage, canAsk, cleanQuestion } from './ask-step.ts'

describe('ask about this step', () => {
  it('answers in the UI language, English unless Hebrew', () => {
    assert.equal(askLanguage('he'), 'he')
    assert.equal(askLanguage('he-IL'), 'he')
    assert.equal(askLanguage('en-US'), 'en')
    assert.equal(askLanguage('fr'), 'en')
    assert.equal(askLanguage(undefined), 'en')
  })

  it('sends a question of one line within the server limit', () => {
    assert.equal(cleanQuestion('  can I use\n oil  instead? '), 'can I use oil instead?')
    assert.equal(canAsk('   \n '), false)
    assert.equal(canAsk('x'.repeat(ASK_QUESTION_MAX)), true)
    assert.equal(canAsk('x'.repeat(ASK_QUESTION_MAX + 1)), false)
    assert.equal(canAsk(`  ${'x'.repeat(ASK_QUESTION_MAX)}  `), true)
  })

  it('tells no provider and too many questions apart from other failures', () => {
    assert.equal(askFailure(new ApiError(503, 'no provider')), 'unavailable')
    assert.equal(askFailure(new ApiError(429, 'slow down')), 'busy')
    assert.equal(askFailure(new ApiError(400, 'too long')), 'error')
    assert.equal(askFailure(new TypeError('Failed to fetch')), 'error')
  })

  it('remembers that the server has no provider', () => {
    askAvailability.reset()
    assert.equal(askAvailability.isUnavailable(), false)
    askAvailability.markUnavailable()
    assert.equal(askAvailability.isUnavailable(), true)
    askAvailability.reset()
  })
})
