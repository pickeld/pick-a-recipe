/** A device timestamp (Unix seconds) as a local date and time. */
export function formatDeviceDate(seconds: number, language: string): string {
  const locale = language.startsWith('he') ? 'he-IL' : 'en-GB'
  return new Date(seconds * 1000).toLocaleString(locale, { dateStyle: 'medium', timeStyle: 'short' })
}
