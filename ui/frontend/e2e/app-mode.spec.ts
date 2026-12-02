import { BRIDGE_API_LEVEL } from '../src/lib/native/bridge-types.ts'
import { ICS_URL, expect, openIcsFeed, recipe, sent, test } from './fixtures.ts'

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
    expect.objectContaining({ data: { title: 'Extract a recipe', metadata: { url: expect.stringMatching(/\/$/), v: BRIDGE_API_LEVEL } } }),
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

test('removes a worker left from browser use, reloading once', async ({ page }) => {
  // A static file, not the SPA, so the app's own cleanup cannot run here.
  await page.goto('/favicon.svg')
  await page.evaluate(async () => {
    await navigator.serviceWorker.register('/sw.js')
    await navigator.serviceWorker.ready
    if (!navigator.serviceWorker.controller) {
      await new Promise((resolve) => navigator.serviceWorker.addEventListener('controllerchange', resolve, { once: true }))
    }
    await (await caches.open('unrelated')).put('/unrelated', new Response('kept'))
  })
  const seeded = await page.evaluate(() => caches.keys())
  expect(seeded.some((name) => name.startsWith('workbox-precache-'))).toBe(true)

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

test.describe('with wake-lock grants left to the test', () => {
  test.use({ nativeReplies: {} })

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
    await expect(page.getByRole('button', { name: 'Screen may sleep' })).toHaveAttribute('aria-pressed', 'false')
    await grant(0)
    await expect(page.getByRole('button', { name: 'Screen stays on' })).toHaveAttribute('aria-pressed', 'true')
    const [[, first]] = await leases()

    await setVisibility('hidden')
    await expect.poll(leases).toEqual([[true, first], [false, first]])
    await expect(page.getByRole('button', { name: 'Screen may sleep' })).toBeVisible()

    await setVisibility('visible')
    await expect.poll(async () => (await leases()).length).toBe(3)
    await grant(2)
    await expect(page.getByRole('button', { name: 'Screen stays on' })).toBeVisible()
    const second = (await leases())[2][1]
    expect(second).not.toBe(first)

    await page.evaluate(() => window.__par?.emit('navigate', { path: '/library' }))
    await expect.poll(async () => (await leases()).slice(3)).toEqual([[false, second]])
  })
})

test('the screen stays on as soon as the app grants the lease', async ({ page }) => {
  await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: recipe('a') }))
  await page.goto('/library/a/cook')
  await expect(page.getByRole('button', { name: 'Screen stays on' })).toHaveAttribute('aria-pressed', 'true')
  expect((await sent(page, 'wakeLock', 'set')).map((m) => m.data.enabled)).toEqual([true])
})
