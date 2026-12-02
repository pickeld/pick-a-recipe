import { test as base, type BrowserContext, type Page } from '@playwright/test'

export { expect } from '@playwright/test'

export type Envelope = { id: string; component: string; event: string; data: Record<string, unknown> }

declare global {
  interface Window {
    __sent: Envelope[]
  }
}

const SIGNED_IN = { user: 'cook', is_admin: false, auth_mode: 'local', local_auth_enabled: true }

// Only what the shell and the home page fetch on load; anything else is a 404.
const FIXTURES: Record<string, unknown> = {
  '/api/me': SIGNED_IN,
  '/api/jobs': { jobs: [] },
  '/api/history': { items: [], total: 0, limit: 5, offset: 0 },
  '/api/pending-uploads': { pending_uploads: [] },
  '/api/kitchen/shopping/lists': { lists: [] },
  '/api/kitchen/recipes': { items: [], total: 0, limit: 1, offset: 0 },
}

async function mockApi(context: BrowserContext, signedIn: boolean): Promise<void> {
  // context.route, not page.route: it also sees requests made by a service worker.
  await context.route(/\/api\//, (route) => {
    const path = new URL(route.request().url()).pathname
    if (!signedIn) return route.fulfill({ status: 401, json: { error: 'Not authenticated' } })
    if (path in FIXTURES) return route.fulfill({ json: FIXTURES[path] })
    return route.fulfill({ status: 404, json: { error: `no fixture for ${path}` } })
  })
  await context.route(/\/socket\.io\//, (route) => route.abort())
  await context.routeWebSocket(/\/socket\.io\//, (ws) => ws.close())
}

/** Stands in for the Android shell's ParBridge and records every message the page posts. */
async function recordBridge(context: BrowserContext): Promise<void> {
  await context.addInitScript(() => {
    window.__sent = []
    Object.defineProperty(window, 'ParBridge', {
      value: { postMessage: (json: string) => window.__sent.push(JSON.parse(json)) },
    })
  })
}

export const sent = (page: Page, component: string, event: string) =>
  page.evaluate(([c, e]) => window.__sent.filter((m) => m.component === c && m.event === e), [component, event])

export const test = base.extend<{ signedIn: boolean }>({
  signedIn: [true, { option: true }],
  context: async ({ context, signedIn }, provide) => {
    await mockApi(context, signedIn)
    await recordBridge(context)
    await provide(context)
  },
})
