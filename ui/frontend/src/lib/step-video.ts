/** Deep links into a recipe's source video at the second a step starts (`Step.start_s`). */

const VIDEO_ID = /^[A-Za-z0-9_-]{11}$/
const YOUTUBE_HOSTS = new Set(['youtube.com', 'www.youtube.com', 'm.youtube.com'])

/**
 * The video id of a YouTube watch, youtu.be or Shorts link, or null for anything else.
 * Only http(s) links without credentials count, and only a well-formed 11-character id.
 */
export function youtubeVideoId(source: string): string | null {
  let url: URL
  try {
    url = new URL(source)
  } catch {
    return null
  }
  if ((url.protocol !== 'https:' && url.protocol !== 'http:') || url.username || url.password) return null
  const host = url.hostname.toLowerCase()
  let id: string | null = null
  if (host === 'youtu.be') {
    id = url.pathname.match(/^\/([^/]+)\/?$/)?.[1] ?? null
  } else if (YOUTUBE_HOSTS.has(host)) {
    if (url.pathname === '/watch' || url.pathname === '/watch/') id = url.searchParams.get('v')
    else id = url.pathname.match(/^\/shorts\/([^/]+)\/?$/)?.[1] ?? null
  }
  return id !== null && VIDEO_ID.test(id) ? id : null
}

/**
 * The canonical watch URL starting at `startS`, built from the parsed id only, or null when the
 * source is not a YouTube video or the start is not a whole number of seconds from 0.
 */
export function stepVideoUrl(source: string | null | undefined, startS: unknown): string | null {
  if (typeof startS !== 'number' || !Number.isSafeInteger(startS) || startS < 0 || !source) return null
  const id = youtubeVideoId(source)
  return id ? `https://www.youtube.com/watch?v=${id}&t=${startS}s` : null
}

/** `m:ss`, or `h:mm:ss` from an hour. */
export function clockTime(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}
