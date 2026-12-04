/** The locale the UI formats dates in: the app's language, never the browser's (a Hebrew app in an English WebView). */
export function uiLocale(language: string | undefined): string {
  return language?.startsWith('he') ? 'he-IL' : 'en-GB'
}

/**
 * A server timestamp as a Date. SQLite's CURRENT_TIMESTAMP is UTC written without a zone
 * ("2026-12-04 09:30:00"), so a zoneless value is read as UTC. Invalid input gives an invalid Date.
 */
export function parseServerTime(raw: string): Date {
  const iso = raw.trim().replace(' ', 'T')
  const zoned = /(?:Z|[+-]\d\d:?\d\d)$/i.test(iso) || !/T\d/.test(iso)
  return new Date(zoned ? iso : iso + 'Z')
}

/** A server timestamp as a local date and time in the UI language; the raw text when it does not parse. */
export function formatServerTime(raw: string | null | undefined, language: string | undefined): string {
  if (!raw) return ''
  const date = parseServerTime(String(raw))
  if (isNaN(date.getTime())) return String(raw)
  return date.toLocaleString(uiLocale(language), { dateStyle: 'medium', timeStyle: 'short' })
}

const MINUTE = 60_000
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR

/** "5 min ago" for a server timestamp in the UI language, a date after a week, '' when it does not parse. */
export function formatServerAge(raw: string | null | undefined, language: string | undefined, now = Date.now()): string {
  if (!raw) return ''
  const date = parseServerTime(String(raw))
  const diff = now - date.getTime()
  if (isNaN(diff)) return ''
  const locale = uiLocale(language)
  const hebrew = locale === 'he-IL'
  // Hebrew's short forms abbreviate even the singular ("דק׳"), and CLDR writes a dual or singular word with its
  // number in parentheses after it ("לפני דק׳ (1)", "לפני שעתיים (2)"). The long forms spell the word out, so the
  // number is redundant and is dropped: "לפני דקה", "לפני שעתיים", "לפני 5 דקות".
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: 'auto', style: hebrew ? 'long' : 'short' })
  const ago = (value: number, unit: Intl.RelativeTimeFormatUnit) => {
    const text = rtf.format(value, unit)
    return hebrew ? text.replace(/\s*\(\d+\)/, '') : text
  }
  if (diff < MINUTE) return ago(0, 'second')
  if (diff < HOUR) return ago(-Math.floor(diff / MINUTE), 'minute')
  if (diff < DAY) return ago(-Math.floor(diff / HOUR), 'hour')
  if (diff < 7 * DAY) return ago(-Math.floor(diff / DAY), 'day')
  return date.toLocaleDateString(locale)
}
