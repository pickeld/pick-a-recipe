/** Text for the email code sign-in: the server sends machine codes, this words them. */

import { ApiError } from './api.ts'

export const CODE_LENGTH = 6

export const INVALID_EMAIL_MESSAGE = 'Enter a valid email address.'

/** Keep only the digits of what was typed or pasted, at most one code's worth. */
export function codeDigits(raw: string, length = CODE_LENGTH): string {
  return raw.replace(/\D/g, '').slice(0, length)
}

export function emailLooksValid(raw: string): boolean {
  const text = raw.trim()
  return text.length <= 254 && /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(text)
}

function waitText(seconds: number | undefined): string {
  if (!seconds) return 'a moment'
  if (seconds < 90) return `${seconds} seconds`
  return `${Math.ceil(seconds / 60)} minutes`
}

/** What to tell the person when asking for or checking a code failed. */
export function emailSignInError(err: unknown): string {
  if (!(err instanceof ApiError)) return 'Something went wrong. Check your connection and try again.'
  switch (err.code) {
    case 'invalid_email':
      return INVALID_EMAIL_MESSAGE
    case 'email_not_allowed':
      return "This email provider isn't supported. Use another address."
    case 'throttled':
      return `Too many tries. Wait ${waitText(err.retryAfter)} and try again.`
    case 'too_many_signups':
      return 'Too many new accounts were created from this network. Try again later.'
    case 'invalid_code':
      return 'That code is wrong or has expired. Check it, or ask for a new one.'
    case 'mail_failed':
      return "We couldn't send the email. Try again in a moment."
    default:
      return err.status >= 500
        ? 'The server had a problem. Try again in a moment.'
        : 'Something went wrong. Try again.'
  }
}
