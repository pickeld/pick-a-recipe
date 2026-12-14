import { BRIDGE_API_LEVEL } from '../src/lib/native/bridge-types.ts'
import type { BrowserContext, Page } from '@playwright/test'
import {
  ICS_URL,
  NATIVE_REPLIES,
  expect,
  lastOverlayState,
  offlineStore,
  open,
  openIcsFeed,
  persistedQueries,
  seedOfflineStore,
  stubShopping,
  recipe,
  sent,
  setVisibility,
  startVisibility,
  stubSocket,
  test,
  type SocketStub,
} from './fixtures.ts'

test('renders the content without web chrome and sends the page title', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Pick-a-Recipe' })).toBeVisible()
  await expect(page.locator('html')).toHaveClass(/native-app/)
  await expect(page.locator('main')).toHaveCount(1)
  await expect(page.locator('[data-slot="sidebar"]')).toHaveCount(0)
  await expect(page.locator('[data-slot="sidebar-trigger"]')).toHaveCount(0)
  await expect(page.locator('header')).toHaveCount(0)
  await expect(page.locator('a[href="/logout"]')).toHaveCount(0)

  await expect.poll(() => sent(page, 'page', 'title')).toContainEqual(
    expect.objectContaining({ data: { title: 'Extraction', metadata: { url: expect.stringMatching(/\/$/), v: BRIDGE_API_LEVEL } } }),
  )
})

test.describe('with an expired session', () => {
  test.use({ signedIn: false })

  test('tells the app once and never visits /login', async ({ page }) => {
    const visited: string[] = []
    page.on('framenavigated', (frame) => {
      if (frame === page.mainFrame()) visited.push(new URL(frame.url()).pathname)
    })
    const unauthorized: string[] = []
    page.on('response', (response) => {
      if (response.status() === 401) unauthorized.push(response.url())
    })

    await page.goto('/')
    await expect.poll(() => unauthorized.length).toBeGreaterThan(1)
    await expect.poll(() => sent(page, 'app', 'auth.expired')).toHaveLength(1)
    await page.waitForLoadState('networkidle')
    expect(await sent(page, 'app', 'auth.expired')).toHaveLength(1)
    expect(visited).not.toContain('/login')
    expect(new URL(page.url()).pathname).toBe('/')
  })
})

test('removes a worker left from browser use, reloading once', async ({ page, context }) => {
  // The site ships no worker any more, so a stand-in plays the one an earlier version left behind.
  await context.route(/\/legacy-sw\.js$/, (route) =>
    route.fulfill({
      contentType: 'text/javascript',
      body: "self.addEventListener('install', () => self.skipWaiting()); self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim())); self.addEventListener('fetch', () => {})",
    }))
  // A static file, not the SPA, so the app's own cleanup cannot run here.
  await page.goto('/favicon-96x96.png')
  await page.evaluate(async () => {
    await navigator.serviceWorker.register('/legacy-sw.js')
    await navigator.serviceWorker.ready
    if (!navigator.serviceWorker.controller) {
      await new Promise((resolve) => navigator.serviceWorker.addEventListener('controllerchange', resolve, { once: true }))
    }
    await (await caches.open('unrelated')).put('/unrelated', new Response('kept'))
    await (await caches.open('workbox-precache-v2-https://x/')).put('/index.html', new Response('shell'))
    await (await caches.open('par-img-v1:somebody')).put('/api/kitchen/images/i1', new Response('jpeg'))
  })

  const loads: string[] = []
  page.on('load', () => loads.push(page.url()))
  await page.goto('/')
  await expect.poll(() => loads.length).toBe(2)
  await expect(page.getByRole('heading', { name: 'Pick-a-Recipe' })).toBeVisible()

  const after = await page.evaluate(async () => ({
    controlled: navigator.serviceWorker.controller !== null,
    registrations: (await navigator.serviceWorker.getRegistrations()).length,
    caches: await caches.keys(),
  }))
  expect(after.controlled).toBe(false)
  expect(after.registrations).toBe(0)
  expect(after.caches).toEqual(['unrelated'])
  await page.waitForLoadState('networkidle')
  expect(loads).toHaveLength(2)
})

declare global {
  interface Window {
    __leaked?: boolean
  }
}

test.describe('saved kitchen data', () => {
  const SECRETS: Record<string, string> = { cook: 'Cook’s secret stew', ann: 'Ann’s private pie' }
  const me = (user: string) => ({ user, is_admin: false, auth_mode: 'local', local_auth_enabled: true })
  const heading = (page: Page, user: string) => page.getByRole('heading', { name: SECRETS[user] })

  /** Serves `account()`'s library; answers for `slow` accounts wait, so saved data gets every chance to paint first. */
  async function serveAccounts(context: BrowserContext, account: () => string, slow: string[] = []) {
    const wait = () => (slow.includes(account()) ? new Promise((resolve) => setTimeout(resolve, 1500)) : undefined)
    await context.route(/\/api\/me$/, async (route) => {
      await wait()
      await route.fulfill({ json: me(account()) })
    })
    await context.route(/\/api\/kitchen\/recipes(\?.*)?$/, async (route) => {
      await wait()
      await route.fulfill({ json: { items: [{ ...recipe('a'), name: SECRETS[account()] }], total: 1, limit: 24, offset: 0 } })
    })
  }

  /** From the next load on, notes whether `text` is ever in the document. */
  const watchFor = (page: Page, text: string) => page.addInitScript((secret) => {
    window.__leaked = false
    new MutationObserver(() => {
      if (document.body?.textContent?.includes(secret)) window.__leaked = true
    }).observe(document, { childList: true, subtree: true, characterData: true })
  }, text)

  test('never paints one account’s saved library for another', async ({ page, context }) => {
    let account = 'cook'
    await serveAccounts(context, () => account, ['ann'])
    await page.goto('/library')
    await expect(heading(page, 'cook')).toBeVisible()
    await expect.poll(() => persistedQueries(page)).toContain(SECRETS.cook)

    await watchFor(page, SECRETS.cook)
    account = 'ann'
    await page.reload()
    await expect(heading(page, 'ann')).toBeVisible()
    await expect.poll(() => persistedQueries(page, 'ann')).toContain(SECRETS.ann)
    expect(await persistedQueries(page)).toBe('')
    expect(await page.evaluate(() => window.__leaked)).toBe(false)
  })

  test('a 401 purges the saved data before any of it paints', async ({ page, context }) => {
    await serveAccounts(context, () => 'cook')
    await page.goto('/library')
    await expect.poll(() => persistedQueries(page)).toContain(SECRETS.cook)

    await watchFor(page, SECRETS.cook)
    await context.route(/\/api\//, (route) => route.fulfill({ status: 401, json: { error: 'Not authenticated' } }))
    await page.reload()
    await expect.poll(() => sent(page, 'app', 'auth.expired')).toHaveLength(1)
    await expect.poll(() => page.evaluate(() => localStorage.getItem(`par:lastUser:${location.origin}`))).toBeNull()
    await expect.poll(() => persistedQueries(page)).toBe('')
    expect(await page.evaluate(() => window.__leaked)).toBe(false)
  })

  test('paints the last confirmed user’s library while the server is unreachable, reload after reload', async ({ page, context }) => {
    await serveAccounts(context, () => 'cook')
    await page.goto('/library')
    await expect.poll(() => persistedQueries(page)).toContain(SECRETS.cook)

    await context.route(/\/api\//, (route) => route.abort('connectionrefused'))
    const failures: number[] = []
    page.on('requestfailed', (request) => {
      if (new URL(request.url()).pathname === '/api/kitchen/recipes') failures.push(Date.now())
    })
    const savedAt = async () => {
      const raw = await persistedQueries(page)
      return raw ? (JSON.parse(JSON.parse(raw)) as { timestamp: number }).timestamp : 0
    }
    for (const round of [1, 2]) {
      await page.reload()
      await expect(heading(page, 'cook')).toBeVisible()
      // The refetch and its one retry both fail, and the list stays on screen.
      await expect.poll(() => failures.length).toBe(2 * round)
      await expect(page.getByText('Failed to fetch')).toHaveCount(0)
      await expect(heading(page, 'cook')).toBeVisible()
      // Saved again after the failure (the earlier save came a retry delay before it), still with the list.
      await expect.poll(savedAt).toBeGreaterThanOrEqual(failures[failures.length - 1] - 100)
      expect(await persistedQueries(page)).toContain(SECRETS.cook)
    }
  })

  test('a recipe the server says is gone leaves the screen and the saved data', async ({ page, context }) => {
    let gone = false
    await context.route(/\/api\/kitchen\/recipes\/a$/, (route) =>
      gone ? route.fulfill({ status: 404, json: { error: 'Recipe not found' } }) : route.fulfill({ json: recipe('a') }))
    await page.goto('/library/a')
    await expect(page.getByRole('heading', { name: 'Recipe A' })).toBeVisible()
    await expect.poll(() => persistedQueries(page)).toContain('Recipe A')

    gone = true
    await page.reload()
    await expect(page.getByText('Recipe not found')).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Recipe A' })).toHaveCount(0)
    await expect.poll(() => persistedQueries(page)).not.toContain('Recipe A')
  })
})

test.describe('the shopping outbox', () => {
  const me = (user: string) => ({ user, is_admin: false, auth_mode: 'local', local_auth_enabled: true })

  test('only ever replays a user’s edits under that user’s session', async ({ page, context }) => {
    let account = 'cook'
    let server: 'ok' | 'unreachable' = 'unreachable'
    await context.route(/\/api\/me$/, (route) => route.fulfill({ json: me(account) }))
    const synced = await stubShopping(context, () => server)
    await page.goto('/shopping')
    await page.getByLabel('Oat milk').click()
    await expect(page.getByLabel('Oat milk')).toBeChecked()
    await expect(page.getByText('1 pending')).toBeVisible()

    // Someone else signs in while this page still holds the edit, and the connection comes back.
    const lastUser = () => page.evaluate(() => localStorage.getItem(`par:lastUser:${location.origin}`))
    account = 'ann'
    server = 'ok'
    await page.evaluate(() => dispatchEvent(new Event('online')))
    await expect.poll(lastUser).toBe('ann')
    expect(synced).toEqual([])

    await page.reload()
    await expect(page.getByLabel('Oat milk')).not.toBeChecked()
    await page.evaluate(() => dispatchEvent(new Event('online')))
    await expect(page.getByText('1 pending')).toHaveCount(0)
    expect(synced).toEqual([])

    account = 'cook'
    await page.reload()
    await expect.poll(() => synced).toEqual([[expect.objectContaining({ op: 'update', id: 1, patch: { checked: true } })]])
  })

  const LEGACY = { 'shopping:queue': [{ op: 'delete', id: 1, client_ts: '2026-12-01T10:00:00Z' }], 'shopping:payload:1': {} }

  test('replays the queue kept before it was per user, once, as the user signed in', async ({ page, context }) => {
    const synced = await stubShopping(context)
    await page.goto('/favicon-96x96.png')
    await seedOfflineStore(page, LEGACY)
    await page.goto('/shopping')
    await expect.poll(() => synced).toEqual([[expect.objectContaining({ op: 'delete', id: 1 })]])
    await expect.poll(async () => Object.keys(await offlineStore(page)).filter((key) => key.startsWith('shopping:'))).toEqual([])
    await page.reload()
    await expect(page.getByLabel('Oat milk')).toBeVisible()
    expect(synced).toHaveLength(1)
  })

  test.describe('signed out', () => {
    test.use({ signedIn: false })

    test('drops the queue kept before it was per user', async ({ page, context }) => {
      const synced = await stubShopping(context)
      await page.goto('/favicon-96x96.png')
      await seedOfflineStore(page, LEGACY)
      await page.goto('/shopping')
      await expect.poll(async () => Object.keys(await offlineStore(page)).filter((key) => key.startsWith('shopping:'))).toEqual([])
      expect(synced).toEqual([])
    })
  })
})

test.describe('sharing the calendar feed', () => {
  test.beforeEach(async ({ page }) => {
    await page.clock.install()
    await openIcsFeed(page)
    expect(await page.evaluate(() => typeof window.__par?.receive)).toBe('function')
    await page.getByRole('button', { name: 'Share', exact: true }).click()
    await expect.poll(() => sent(page, 'share', 'open')).toEqual([expect.objectContaining({ data: expect.objectContaining({ url: ICS_URL }) })])
  })

  test('opens the app sheet and claims no copy once the app replies', async ({ page }) => {
    const [request] = await sent(page, 'share', 'open')
    await page.evaluate((m) => window.__par?.receive({ id: m.id, component: m.component, event: m.event, data: { ok: true } }), request)
    await expect(page.locator('[data-sonner-toast]')).toHaveCount(0)
    await page.clock.runFor(6000)
    await expect(page.getByText('Copied', { exact: true })).toHaveCount(0)
    expect(await sent(page, 'clipboard', 'write')).toEqual([])
  })

  test('falls back to copying when the app never replies', async ({ page }) => {
    expect(await sent(page, 'clipboard', 'write')).toEqual([])
    await page.clock.runFor(6000)
    await expect.poll(() => sent(page, 'clipboard', 'write')).toEqual([expect.objectContaining({ data: expect.objectContaining({ text: ICS_URL }) })])
  })
})

test('opens a recipe source in the app browser, never in the WebView', async ({ page, context }) => {
  const source = 'https://cooking.example/soup'
  await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: recipe('a', source) }))
  await page.goto('/library/a')
  const popups: string[] = []
  context.on('page', (popup) => popups.push(popup.url()))
  await page.getByRole('link', { name: 'Original' }).click()
  await expect.poll(() => sent(page, 'browser', 'open')).toEqual([expect.objectContaining({ data: expect.objectContaining({ url: source }) })])
  const [request] = await sent(page, 'browser', 'open')
  await page.evaluate((m) => window.__par?.receive({ id: m.id, component: m.component, event: m.event, data: { ok: true } }), request)
  await expect(page.getByRole('heading', { name: 'Recipe A' })).toBeVisible()
  expect(new URL(page.url()).pathname).toBe('/library/a')
  expect(popups).toEqual([])
})

test('shows the app’s timer snapshots and leaves the alarm to the app', async ({ page }) => {
  const start = new Date('2026-12-02T12:00:00Z').getTime()
  await page.clock.install({ time: start })
  await page.goto('/')
  await expect.poll(() => sent(page, 'timers', 'list')).toHaveLength(1)
  await page.clock.pauseAt(start + 10_000)
  const timer = { id: 't1', label: 'Pasta', recipe: 'Soup', endsAt: start + 75_000, duration: 600, done: false }
  const broadcast = (timers: object[], revision: number) =>
    page.evaluate(([list, rev]) => window.__par?.emit('timersChanged', { timers: list, revision: rev }), [timers, revision] as const)

  await broadcast([timer], 1)
  const chip = page.locator('div.rounded-full', { hasText: 'Pasta' })
  await expect(chip).toContainText('1:05')
  await page.clock.runFor(5000)
  await expect(chip).toContainText('1:00')
  await chip.getByRole('button', { name: 'Pause' }).click()
  await expect.poll(() => sent(page, 'timers', 'toggle')).toEqual([expect.objectContaining({ data: expect.objectContaining({ id: 't1' }) })])

  await page.clock.runFor(70_000)
  await expect(chip).toContainText('0:00')
  await broadcast([{ ...timer, done: true }], 2)
  await expect(chip.getByRole('button', { name: 'Pause' })).toHaveCount(0)
  await page.clock.runFor(1000)
  await expect(page.getByText('Timer done: Pasta')).toHaveCount(0)
  expect(await sent(page, 'haptic', 'play')).toEqual([])
})

test.describe('with an app that never answers timers.list', () => {
  test.use({ nativeReplies: { 'wakeLock.set': NATIVE_REPLIES['wakeLock.set'] } })

  test('says the timers could not be loaded once the reply times out', async ({ page }) => {
    await page.clock.install()
    await page.goto('/')
    await expect.poll(() => sent(page, 'timers', 'list')).toHaveLength(1)
    await expect(page.getByText('Could not load your timers.')).toHaveCount(0)
    await page.clock.runFor(5000)
    await expect(page.getByText('Could not load your timers.')).toBeVisible()
  })
})

test.describe('with wake-lock grants left to the test', () => {
  test.use({ nativeReplies: { 'timers.list': NATIVE_REPLIES['timers.list'] } })

  test('keeps the cook screen awake through the app and lets go when hidden or when the app navigates away', async ({ page }) => {
    await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: recipe('a') }))
    await page.goto('/library/a/cook')
    const leases = async () => (await sent(page, 'wakeLock', 'set')).map((m) => [m.data.enabled, m.data.leaseId])
    const grant = async (index: number) => {
      const message = (await sent(page, 'wakeLock', 'set'))[index]
      await page.evaluate((m) => window.__par?.receive({ id: m.id, component: m.component, event: m.event, data: { ok: true } }), message)
    }
    const setVisibility = (state: 'visible' | 'hidden') => page.evaluate((value) => {
      Object.defineProperty(document, 'visibilityState', { value, configurable: true })
      document.dispatchEvent(new Event('visibilitychange'))
    }, state)

    await expect.poll(leases).toEqual([[true, expect.any(String)]])
    await expect(page.getByRole('switch', { name: 'Keep screen on' })).toHaveAttribute('aria-checked', 'false')
    await grant(0)
    await expect(page.getByRole('switch', { name: 'Keep screen on' })).toHaveAttribute('aria-checked', 'true')
    const [[, first]] = await leases()

    await setVisibility('hidden')
    await expect.poll(leases).toEqual([[true, first], [false, first]])
    await expect(page.getByRole('switch', { name: 'Keep screen on' })).toHaveAttribute('aria-checked', 'false')

    await setVisibility('visible')
    await expect.poll(async () => (await leases()).length).toBe(3)
    await grant(2)
    await expect(page.getByRole('switch', { name: 'Keep screen on' })).toHaveAttribute('aria-checked', 'true')
    const second = (await leases())[2][1]
    expect(second).not.toBe(first)

    await page.evaluate(() => window.__par?.emit('navigate', { path: '/library' }))
    await expect.poll(async () => (await leases()).slice(3)).toEqual([[false, second]])
  })
})

test('the screen stays on as soon as the app grants the lease', async ({ page }) => {
  await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: recipe('a') }))
  await page.goto('/library/a/cook')
  await expect(page.getByRole('switch', { name: 'Keep screen on' })).toHaveAttribute('aria-checked', 'true')
  expect((await sent(page, 'wakeLock', 'set')).map((m) => m.data.enabled)).toEqual([true])
  await expect(page.getByRole('status')).toHaveCount(0)
})

test.describe('with an app that refuses the wake lock', () => {
  test.use({ nativeReplies: { ...NATIVE_REPLIES, 'wakeLock.set': { ok: false } } })

  test('says the screen may sleep instead of pointing at HTTPS', async ({ page }) => {
    await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: recipe('a') }))
    await page.goto('/library/a/cook')
    await expect(page.getByRole('status').filter({ hasText: "The screen can't be kept on here." })).toBeVisible()
    await expect(page.getByRole('switch', { name: 'Keep screen on' })).toHaveAttribute('aria-checked', 'false')
  })
})

test.describe('one WebView per tab', () => {
  const JOB = {
    id: 'j1', url: 'https://video.example/1', status: 'running', progress: 40, current_stage: 'transcribe', stage_message: null,
    video_title: 'Soup video', error_message: null, created_at: '2026-01-01 10:00:00', updated_at: '2026-01-01 10:00:00',
    retry_from_history_id: null, llm_tokens_used: 0, queue_priority: 0, user_id: 'cook', attempts: 1, next_run_at: null,
    lease_expires_at: null, state_changed_at: null,
  }
  const UPLOAD = {
    upload_id: 'u1', job_id: 'j1', output_target: 'Tandoor', best_image_index: 0, selected_image_index: 0, candidate_images: [],
    recipe: { '@context': 'https://schema.org', '@type': 'Recipe', url: '', name: 'Waiting Soup' },
  }

  async function webView(page: Page, visibility: DocumentVisibilityState, path = '/'): Promise<SocketStub> {
    await startVisibility(page, visibility)
    const socket = await stubSocket(page)
    await open(page, path)
    await expect.poll(() => socket.open).toBe(1)
    return socket
  }

  const joins = (socket: SocketStub) => socket.received.filter((m) => m.event === 'subscribe_job').map((m) => [m.connection, ...m.args])

  test('every WebView hands a job failure to the app toast under one key', async ({ page, context }) => {
    const other = await context.newPage()
    const sockets = [await webView(page, 'visible'), await webView(other, 'hidden')]
    for (const socket of sockets) socket.emit('job_failed', { job_id: 'j1', error: 'Video unavailable' })
    for (const view of [page, other]) {
      await expect.poll(async () => (await sent(view, 'toast', 'show')).map((m) => m.data)).toEqual([
        expect.objectContaining({ kind: 'error', message: 'Video unavailable', key: 'job-failed-j1' }),
      ])
      await expect(view.getByText('Video unavailable')).toBeVisible()
      await expect(view.locator('[data-sonner-toast]')).toHaveCount(0)
    }
  })

  test('a job page leaves the failure toast to the app', async ({ page }) => {
    await page.route(/\/api\/jobs\/j1$/, (route) => route.fulfill({ json: JOB }))
    const socket = await webView(page, 'visible', '/jobs/j1')
    const refetched = page.waitForResponse(/\/api\/jobs\/j1$/)
    socket.emit('job_failed', { job_id: 'j1', error: 'Video unavailable' })
    await refetched
    await expect.poll(async () => (await sent(page, 'toast', 'show')).map((m) => m.data.key)).toEqual(['job-failed-j1'])
    await expect(page.locator('[data-sonner-toast]')).toHaveCount(0)
  })

  test('a pending preview waits for its WebView to be on screen', async ({ page, context }) => {
    await context.route(/\/api\/pending-uploads$/, (route) => route.fulfill({ json: { pending_uploads: [UPLOAD] } }))
    const other = await context.newPage()
    await webView(page, 'visible')
    await expect(page.getByRole('dialog', { name: 'Review recipe' })).toBeVisible()

    const fetched = other.waitForResponse(/\/api\/pending-uploads$/)
    await webView(other, 'hidden')
    await fetched
    await expect(other.getByRole('dialog')).toHaveCount(0)
    await expect(other.locator('[data-sonner-toast]')).toHaveCount(0)
    await setVisibility(other, 'visible')
    await expect(other.getByRole('dialog', { name: 'Review recipe' })).toBeVisible()

    await page.getByLabel('Name', { exact: true }).fill('Edited Soup')
    await setVisibility(page, 'hidden')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    expect(await lastOverlayState(page)).toEqual({ open: false })
    await setVisibility(page, 'visible')
    await expect(page.getByLabel('Name', { exact: true })).toHaveValue('Edited Soup')
  })

  test('a preview pushed to a hidden WebView waits for it to be on screen', async ({ page }) => {
    let pending: object[] = []
    await page.route(/\/api\/pending-uploads$/, (route) => route.fulfill({ json: { pending_uploads: pending } }))
    const loaded = page.waitForResponse(/\/api\/pending-uploads$/)
    const socket = await webView(page, 'hidden')
    await loaded
    pending = [UPLOAD]
    const refetched = page.waitForResponse(/\/api\/pending-uploads$/)
    socket.emit('recipe_preview', { ...UPLOAD, image_data: null })
    await refetched
    await expect(page.locator('[data-sonner-toast]')).toHaveCount(0)
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await setVisibility(page, 'visible')
    await expect(page.getByRole('dialog', { name: 'Review recipe' })).toBeVisible()
  })

  test('a hidden WebView idles its socket after exactly 60 s and the resume rejoins the job room', async ({ page }) => {
    const start = new Date('2026-12-02T12:00:00Z').getTime()
    await page.clock.install({ time: start })
    const fetches: string[] = []
    await page.route(/\/api\/jobs\/j1$/, (route) => route.fulfill({ json: JOB }))
    page.on('request', (request) => fetches.push(new URL(request.url()).pathname))
    const socket = await webView(page, 'visible', '/jobs/j1')
    await expect.poll(() => joins(socket)).toEqual([[1, 'j1']])

    await page.clock.pauseAt(start + 60_000)
    await setVisibility(page, 'hidden')
    await page.clock.runFor(59_999)
    // Real time for a disconnect to reach the stub, had the grace been shorter.
    await page.waitForTimeout(300)
    expect(socket.open).toBe(1)
    await page.clock.runFor(1)
    await expect.poll(() => socket.open).toBe(0)

    // The app came back, but this tab is still off screen: refetch and rejoin, then idle again later.
    fetches.length = 0
    await page.evaluate(() => window.__par?.emit('appResumed', {}))
    await expect.poll(() => joins(socket)).toEqual([[1, 'j1'], [2, 'j1']])
    await expect.poll(() => fetches).toEqual(expect.arrayContaining(['/api/jobs/j1', '/api/pending-uploads']))
    await page.clock.runFor(60_000)
    await expect.poll(() => socket.open).toBe(0)

    await setVisibility(page, 'visible')
    await expect.poll(() => joins(socket)).toEqual([[1, 'j1'], [2, 'j1'], [3, 'j1']])
    expect(socket.connections).toBe(3)
  })
})
