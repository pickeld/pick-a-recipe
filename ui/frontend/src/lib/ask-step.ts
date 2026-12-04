/**
 * Cook mode's "ask about this step": the pure parts, so node tests can reach them.
 * The request itself is `kitchen.askStep`.
 */
import { ApiError } from './api.ts'

/** The server refuses longer questions with 400. */
export const ASK_QUESTION_MAX = 300

export type AskLanguage = 'en' | 'he'
export type AskFailure = 'unavailable' | 'busy' | 'error'

/** The UI language the answer should be written in; the server accepts only these two. */
export function askLanguage(lang: string | undefined): AskLanguage {
  return lang?.toLowerCase().startsWith('he') ? 'he' : 'en'
}

export function cleanQuestion(text: string): string {
  return text.split(/\s+/).filter(Boolean).join(' ')
}

export function canAsk(text: string): boolean {
  const question = cleanQuestion(text)
  return question.length > 0 && question.length <= ASK_QUESTION_MAX
}

/** 503: no AI provider on this server. 429: the per-user limit or a request still running. */
export function askFailure(err: unknown): AskFailure {
  if (err instanceof ApiError && err.status === 503) return 'unavailable'
  if (err instanceof ApiError && err.status === 429) return 'busy'
  return 'error'
}

// Once the server says it has no AI provider, the control stays hidden until the page reloads.
let unavailable = false

export const askAvailability = {
  isUnavailable: (): boolean => unavailable,
  markUnavailable: (): void => {
    unavailable = true
  },
  /** Tests only. */
  reset: (): void => {
    unavailable = false
  },
}
