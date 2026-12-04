import { expect, test as base, type BrowserContext, type Locator, type Page, type WebSocketRoute } from '@playwright/test'

export { expect }

export type Envelope = { id: string; component: string; event: string; data: Record<string, unknown> }

declare global {
  interface Window {
    __sent: Envelope[]
    __setVisibility?: (state: DocumentVisibilityState) => void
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
  '/api/kitchen/plan': { entries: [], nutrition: {} },
}

export const ICS_URL = 'http://lan.test/ics/secret-token.ics'

export const recipe = (id: string, sourceUrl = '') => ({
  id, slug: id, name: `Recipe ${id.toUpperCase()}`, description: '', servings: null, base_servings: null, yield_text: '',
  prep_time: '', cook_time: '', total_time: '', total_minutes: null, source_url: sourceUrl, source_kind: 'manual', language: 'en',
  cuisine: '', category: '', tags: [], images: [], image_url: null, ingredients: [], steps: [], nutrition: null, collections: [],
  user: { favorite: false, rating: null, note: '', cook_count: 0, last_cooked: null }, units: 'original',
  created_by: 'cook', created_at: '2026-01-01', updated_at: '2026-01-01', share_links: 0,
})

/** Opens the planner's calendar feed dialog and mints a feed link; GET and POST share one fixture. */
export async function openIcsFeed(page: Page, origin = ''): Promise<void> {
  await page.route(/\/api\/kitchen\/plan\/ics$/, (route) => route.fulfill({ json: { enabled: false, url: ICS_URL } }))
  await page.goto(`${origin}/planner`)
  await page.getByRole('button', { name: 'More actions' }).first().click()
  await page.getByRole('menuitem', { name: 'Calendar feed' }).click()
  await page.getByRole('button', { name: 'Create feed link' }).click()
  await page.getByRole('textbox').waitFor()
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

/** Reply data by `component.event`, so requests a screen sends on load settle instead of timing out. */
export type NativeReplies = Record<string, Record<string, unknown>>

// A shell that grants the cook screen's wake lock and has no timers yet.
export const NATIVE_REPLIES: NativeReplies = { 'wakeLock.set': { ok: true }, 'timers.list': { timers: [], revision: 0 } }

/** Stands in for the Android shell's ParBridge, records every message the page posts and answers `replies`. */
async function recordBridge(context: BrowserContext, replies: NativeReplies): Promise<void> {
  await context.addInitScript((answers) => {
    window.__sent = []
    Object.defineProperty(window, 'ParBridge', {
      value: {
        postMessage: (json: string) => {
          const message = JSON.parse(json) as Envelope
          window.__sent.push(message)
          const data = answers[`${message.component}.${message.event}`]
          if (data) queueMicrotask(() => window.__par?.receive({ id: message.id, component: message.component, event: message.event, data }))
        },
      },
    })
  }, replies)
}

/** This page's document.visibilityState, as a shell reports it for a tab on or off screen. */
export async function startVisibility(page: Page, state: DocumentVisibilityState): Promise<void> {
  await page.addInitScript((initial) => {
    let current = initial
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => current })
    Object.defineProperty(document, 'hidden', { configurable: true, get: () => current === 'hidden' })
    window.__setVisibility = (next) => {
      current = next
      // Bubbles like the browser's own event, so window listeners (TanStack Query's focus manager) see it too.
      document.dispatchEvent(new Event('visibilitychange', { bubbles: true }))
    }
  }, state)
}

export const setVisibility = (page: Page, state: DocumentVisibilityState) => page.evaluate((s) => window.__setVisibility?.(s), state)

// Far beyond any clock jump in a test, so the client never declares the server dead.
const HEARTBEAT_MS = 600_000

export type SocketStub = {
  /** Connections opened so far, and how many are still open. */
  connections: number
  open: number
  /** Events the page emitted, with the 1-based connection that carried each. */
  received: { connection: number; event: string; args: unknown[] }[]
  /** Sends a server event on every open connection. */
  emit(event: string, data: unknown): void
}

/** A Socket.IO server for one page: completes the Engine.IO and namespace handshakes and records emits. */
export async function stubSocket(page: Page): Promise<SocketStub> {
  const open = new Set<WebSocketRoute>()
  const stub: SocketStub = {
    connections: 0,
    open: 0,
    received: [],
    emit: (event, data) => open.forEach((ws) => ws.send(`42${JSON.stringify([event, data])}`)),
  }
  await page.routeWebSocket(/\/socket\.io\//, (ws) => {
    const connection = ++stub.connections
    open.add(ws)
    stub.open = open.size
    ws.onClose(() => {
      open.delete(ws)
      stub.open = open.size
    })
    ws.onMessage((message) => {
      const text = String(message)
      if (text === '2') ws.send('3')
      else if (text === '40' || text.startsWith('40{')) ws.send(`40${JSON.stringify({ sid: `s${connection}` })}`)
      else if (text.startsWith('42')) {
        const [event, ...args] = JSON.parse(text.slice(2))
        stub.received.push({ connection, event, args })
      }
    })
    ws.send(`0${JSON.stringify({ sid: `e${connection}`, upgrades: [], pingInterval: HEARTBEAT_MS, pingTimeout: HEARTBEAT_MS, maxPayload: 1e6 })}`)
  })
  return stub
}

export const sent = (page: Page, component: string, event: string) =>
  page.evaluate(([c, e]) => window.__sent.filter((m) => m.component === c && m.event === e), [component, event])

const withoutMetadata = (data: Record<string, unknown>) => Object.fromEntries(Object.entries(data).filter(([key]) => key !== 'metadata'))

export const visits = async (page: Page) => (await sent(page, 'app', 'visitProposed')).map((m) => withoutMetadata(m.data))
export const lastOverlayState = async (page: Page) => (await sent(page, 'app', 'overlayState')).map((m) => withoutMetadata(m.data)).at(-1)

/** Opens a path in app mode and waits until its screen reported itself rendered. */
export async function open(page: Page, path: string): Promise<void> {
  await page.goto(path)
  await expect.poll(async () => (await sent(page, 'app', 'visitRendered')).some((m) => m.data.path === path)).toBe(true)
}

/** One action must add exactly one proposal for `path`, an advance unless `action` says otherwise, and leave the WebView where it was. */
export async function expectProposal(page: Page, path: string, act: () => Promise<unknown>, action = 'advance'): Promise<void> {
  const url = page.url()
  const before = (await visits(page)).length
  await act()
  await expect.poll(async () => (await visits(page)).slice(before)).toEqual([{ path, action }])
  expect(page.url()).toBe(url)
}

/** The capture-phase interceptor would also propose a plain router Link, so check it really is an AppLink. */
export async function expectLinkProposal(page: Page, link: Locator, path: string, action = 'advance'): Promise<void> {
  await expect(link).toHaveAttribute('data-app-link', '')
  await expectProposal(page, path, () => link.click(), action)
}

/**
 * Sonner stacks toasts and the front one covers the rest until the stack is hovered open. Every toast must
 * be mounted before the hover: a later one shifts the stack and collapses it again.
 */
export async function openToastAction(page: Page, text: string, action: string, count = 2): Promise<void> {
  const toast = page.locator('[data-sonner-toast]', { hasText: text })
  await expect(page.locator('[data-sonner-toast][data-mounted="true"]')).toHaveCount(count)
  await expect(async () => {
    await page.locator('[data-sonner-toast][data-front="true"]').hover()
    await expect(toast).toHaveAttribute('data-expanded', 'true', { timeout: 1000 })
  }).toPass()
  await toast.getByRole('button', { name: action, exact: true }).click()
}

/** The app's IndexedDB key-value store (lib/idb.ts), every value as JSON. */
export const offlineStore = (page: Page) => page.evaluate(() => new Promise<Record<string, string>>((resolve, reject) => {
  const opened = indexedDB.open('pick-a-recipe', 1)
  opened.onupgradeneeded = () => opened.result.createObjectStore('kv')
  opened.onerror = () => reject(opened.error)
  opened.onsuccess = () => {
    const out: Record<string, string> = {}
    const cursor = opened.result.transaction('kv').objectStore('kv').openCursor()
    cursor.onerror = () => reject(cursor.error)
    cursor.onsuccess = () => {
      const at = cursor.result
      if (!at) {
        opened.result.close()
        resolve(out)
        return
      }
      out[String(at.key)] = JSON.stringify(at.value)
      at.continue()
    }
  }
}))

/** The persisted query cache for `user` at the page's origin. */
export const persistedQueries = async (page: Page, user = 'cook') =>
  (await offlineStore(page))[`rq:v1:${new URL(page.url()).origin}|${user}`] ?? ''

/** Writes entries into the app's IndexedDB store; the page must already be on the app's origin. */
export const seedOfflineStore = (page: Page, entries: Record<string, unknown>) => page.evaluate((values) => new Promise<void>((resolve, reject) => {
  const opened = indexedDB.open('pick-a-recipe', 1)
  opened.onupgradeneeded = () => opened.result.createObjectStore('kv')
  opened.onerror = () => reject(opened.error)
  opened.onsuccess = () => {
    const tx = opened.result.transaction('kv', 'readwrite')
    Object.entries(values).forEach(([key, value]) => tx.objectStore('kv').put(value, key))
    tx.oncomplete = () => {
      opened.result.close()
      resolve()
    }
    tx.onabort = () => reject(tx.error)
  }
}), entries)

/**
 * A one-item shopping list ("Oat milk", id 1). Returns the batches the page syncs; `sync` says whether the
 * server is reachable for each one.
 */
export async function stubShopping(context: BrowserContext, sync: () => 'ok' | 'unreachable' = () => 'ok'): Promise<unknown[][]> {
  const item = {
    id: 1, list_id: 1, food: 'Oat milk', quantity: null, unit: '', aisle: 'dairy', checked: false, excluded: false,
    position: 0, note: '', sources: [], manual: true, updated_at: '2026-12-01T10:00:00Z',
  }
  const synced: unknown[][] = []
  await context.route(/\/api\/kitchen\/shopping\/lists$/, (route) => route.fulfill({ json: { lists: [{ id: 1, name: 'Weekly', open_items: 1 }] } }))
  await context.route(/\/api\/kitchen\/shopping(\?list=1)?$/, (route) => route.fulfill({
    json: { list_id: 1, aisles: ['dairy'], groups: [{ aisle: 'dairy', items: [item] }], checked: [], excluded: [] },
  }))
  await context.route(/\/api\/kitchen\/shopping\/sync$/, (route) => {
    if (sync() === 'unreachable') return route.abort('connectionrefused')
    const { ops } = route.request().postDataJSON() as { ops: unknown[] }
    synced.push(ops)
    return route.fulfill({ json: { results: ops.map(() => ({ ok: true })) } })
  })
  return synced
}

export const test = base.extend<{ signedIn: boolean; nativeReplies: NativeReplies }>({
  signedIn: [true, { option: true }],
  nativeReplies: [NATIVE_REPLIES, { option: true }],
  context: async ({ context, signedIn, nativeReplies }, provide) => {
    await mockApi(context, signedIn)
    await recordBridge(context, nativeReplies)
    await provide(context)
  },
})
