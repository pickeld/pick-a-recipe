import { BRIDGE_API_LEVEL } from '../src/lib/native/bridge-types.ts'
import { expect, sent, test } from './fixtures.ts'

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
