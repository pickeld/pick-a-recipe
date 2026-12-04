import type { BasedOn } from './kitchen.ts'

export interface BasedOnLink {
  /** The page to open: always http(s). */
  href: string
  /** The page's recipe name, or its host when the page gave none. */
  label: string
  /** The URL without its query and fragment, for the tooltip. */
  shown: string
}

/** The "Based on" link of a video recipe, or null when there is none or its URL is not a plain http(s) URL. */
export function basedOnLink(basedOn: BasedOn | null | undefined): BasedOnLink | null {
  if (!basedOn || typeof basedOn.url !== 'string') return null
  let url: URL
  try {
    url = new URL(basedOn.url)
  } catch {
    return null
  }
  if ((url.protocol !== 'http:' && url.protocol !== 'https:') || !url.hostname || url.username || url.password) return null
  const name = typeof basedOn.name === 'string' ? basedOn.name.replace(/\s+/g, ' ').trim().slice(0, 200) : ''
  return { href: url.href, label: name || url.hostname.replace(/^www\./i, ''), shown: `${url.origin}${url.pathname}` }
}
