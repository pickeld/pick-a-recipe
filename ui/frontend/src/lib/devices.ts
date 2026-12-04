import { uiLocale } from './date-format.ts'

/** A device timestamp (Unix seconds) as a local date and time. */
export function formatDeviceDate(seconds: number, language: string): string {
  return new Date(seconds * 1000).toLocaleString(uiLocale(language), { dateStyle: 'medium', timeStyle: 'short' })
}
