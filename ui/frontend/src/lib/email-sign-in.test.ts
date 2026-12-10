import assert from 'node:assert/strict'
import { test } from 'node:test'
import { ApiError } from './api.ts'
import { codeDigits, emailLooksValid, emailSignInError } from './email-sign-in.ts'

test('codeDigits keeps digits only and at most six', () => {
  assert.equal(codeDigits('12 34-56'), '123456')
  assert.equal(codeDigits('1234567890'), '123456')
  assert.equal(codeDigits('abc'), '')
  assert.equal(codeDigits('١٢٣456'), '456') // non-ASCII digits are not accepted
})

test('emailLooksValid is a quick check, the server decides', () => {
  assert.ok(emailLooksValid(' a.b+c@gmail.com '))
  for (const bad of ['', 'a', 'a@b', 'a@b.c', 'a b@c.com', '@c.com', 'a@@c.com']) {
    assert.equal(emailLooksValid(bad), false, bad)
  }
  assert.equal(emailLooksValid('a'.repeat(250) + '@c.com'), false)
})

test('every server code has its own plain message', () => {
  const messages = new Set(
    ['invalid_email', 'email_not_allowed', 'throttled', 'too_many_signups', 'invalid_code', 'mail_failed'].map(
      (code) => emailSignInError(new ApiError(400, 'x', code)),
    ),
  )
  assert.equal(messages.size, 6)
})

test('a throttle says how long to wait', () => {
  assert.match(emailSignInError(new ApiError(429, 'x', 'throttled', 42)), /42 seconds/)
  assert.match(emailSignInError(new ApiError(429, 'x', 'throttled', 600)), /10 minutes/)
  assert.match(emailSignInError(new ApiError(429, 'x', 'throttled')), /a moment/)
})

test('unknown failures are generic, and a network error is not blamed on the server', () => {
  assert.match(emailSignInError(new ApiError(500, 'boom')), /server had a problem/)
  assert.match(emailSignInError(new ApiError(418, 'x', 'new_code')), /Something went wrong/)
  assert.match(emailSignInError(new TypeError('Failed to fetch')), /connection/)
})
