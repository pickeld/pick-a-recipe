import type { Page } from '@playwright/test'

import { recipe } from '../fixtures.ts'

export const VIDEO_ID = 'dQw4w9WgXcQ'
export const WATCH = `https://www.youtube.com/watch?v=${VIDEO_ID}&t=65s`

const step = (position: number, text: string, start_s: number | null) =>
  ({ position, section: '', text, timers: [], ingredient_refs: [], start_s })

/** Recipe `a` from `sourceUrl`: the first step starts at 1:05, the second has no time. */
export async function stubTimedRecipe(page: Page, sourceUrl = `https://youtu.be/${VIDEO_ID}`): Promise<void> {
  const steps = [step(0, 'Fry the onion.', 65), step(1, 'Serve.', null)]
  await page.route(/\/api\/kitchen\/recipes\/a$/, (route) =>
    route.fulfill({ json: { ...recipe('a', sourceUrl), source_kind: 'video', steps } }))
}

/** What the Android shell sets before any page script (ParBridge.componentsScript): the components this build implements. */
export async function declareComponents(page: Page, components: string[]): Promise<void> {
  await page.addInitScript((list) => {
    const mark = () => document.documentElement.setAttribute('data-bridge-components', list)
    if (document.documentElement) return mark()
    new MutationObserver((_, observer) => {
      if (document.documentElement) {
        mark()
        observer.disconnect()
      }
    }).observe(document, { childList: true })
  }, components.join(' '))
}
