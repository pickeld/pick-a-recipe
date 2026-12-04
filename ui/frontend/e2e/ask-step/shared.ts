import type { Page, Request } from '@playwright/test'

import { recipe } from '../fixtures.ts'

const step = (position: number, text: string) => ({ position, section: '', text, timers: [], ingredient_refs: [], start_s: null })

export type AskReply = { status?: number; json: unknown; headers?: Record<string, string> }

/**
 * Recipe `a` with two steps, and the ask endpoint answering `reply` for each question. Returns the requests it saw.
 * `gate`, when given, holds every answer until it resolves, so the loading state can be seen.
 */
export async function stubAsk(page: Page, reply: (body: Record<string, unknown>) => AskReply, gate?: Promise<void>): Promise<Request[]> {
  const asked: Request[] = []
  await page.route(/\/api\/kitchen\/recipes\/a$/, (route) =>
    route.fulfill({ json: { ...recipe('a'), steps: [step(0, 'Melt the butter.'), step(1, 'Fold in the flour.')] } }))
  await page.route(/\/api\/kitchen\/recipes\/a\/ai\/ask(\?.*)?$/, async (route) => {
    asked.push(route.request())
    if (gate) await gate
    const { status = 200, json, headers } = reply(route.request().postDataJSON() as Record<string, unknown>)
    await route.fulfill({ status, json, headers })
  })
  return asked
}
