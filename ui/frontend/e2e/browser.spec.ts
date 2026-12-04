import type { Page } from '@playwright/test'

import {
  ICS_URL, expect, offlineStore, openIcsFeed, persistedQueries, recipe, seedOfflineStore, setVisibility, startVisibility, stubShopping, test,
} from './fixtures.ts'

declare global {
  interface Window {
    __copyOk: boolean
    __copied: string[]
    __notified: string[]
  }
}

/** Records what the execCommand fallback copies; `__copyOk = false` makes it fail like a refused copy. */
async function stubExecCommand(page: Page): Promise<void> {
  await page.addInitScript(() => {
    window.__copyOk = true
    window.__copied = []
    document.execCommand = (command: string) => {
      const area = document.activeElement
      if (command === 'copy' && area instanceof HTMLTextAreaElement) window.__copied.push(area.value.slice(area.selectionStart, area.selectionEnd))
      return window.__copyOk
    }
  })
}

const lanOrigin = (baseURL: string | undefined) => String(baseURL).replace('127.0.0.1', 'lan.test')
const copied = (page: Page) => page.evaluate(() => window.__copied)

test('the browser keeps the sidebar, the header and the PWA worker', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Pick-a-Recipe' })).toBeVisible()
  await expect(page.locator('[data-slot="sidebar"]').first()).toBeVisible()
  await expect(page.locator('[data-slot="sidebar-trigger"]')).toBeVisible()
  await expect(page.locator('a[href="/logout"]')).toBeVisible()
  await expect(page.locator('html')).not.toHaveClass(/native-app/)

  await expect.poll(() => page.evaluate(() => navigator.serviceWorker.controller?.state)).toBe('activated')
  expect(await page.evaluate(() => window.__sent)).toEqual([])
})

test('a recipe from a video credits its creator on the recipe page and the public share', async ({ page }) => {
  const creator = { name: '@cookwithme', url: 'https://www.tiktok.com/@cookwithme', upload_date: '2025-11-02' }
  const video = { ...recipe('v', 'https://www.tiktok.com/@cookwithme/video/1'), source_kind: 'video', creator }
  await page.route(/\/api\/kitchen\/recipes\/v$/, (route) => route.fulfill({ json: video }))
  await page.route(/\/api\/public\/share\/tok-v/, (route) => route.fulfill({ json: video }))

  for (const path of ['/library/v', '/s/tok-v']) {
    await page.goto(path)
    const credit = page.getByTestId('creator-credit')
    await expect(credit).toHaveText('from @cookwithme')
    await expect(credit.getByRole('link', { name: '@cookwithme' })).toHaveAttribute('href', creator.url)
  }
})

test('a video recipe links the written recipe it was based on, on the recipe page and the public share', async ({ page }) => {
  const basedOn = { url: 'https://chef.example/recipes/smash?utm_source=yt#print', name: 'Smash burgers' }
  const video = { ...recipe('b', 'https://www.tiktok.com/@cookwithme/video/2'), source_kind: 'video', based_on: basedOn }
  await page.route(/\/api\/kitchen\/recipes\/b$/, (route) => route.fulfill({ json: video }))
  await page.route(/\/api\/public\/share\/tok-b/, (route) => route.fulfill({ json: video }))

  for (const path of ['/library/b', '/s/tok-b']) {
    await page.goto(path)
    const credit = page.getByTestId('based-on')
    await expect(credit).toHaveText('Based on: Smash burgers ↗')
    const link = credit.getByRole('link', { name: 'Smash burgers' })
    await expect(link).toHaveAttribute('href', basedOn.url)
    await expect(link).toHaveAttribute('title', 'https://chef.example/recipes/smash')
    await expect(link).toHaveAttribute('target', '_blank')
    await expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  }
})

test('no based-on link without one, or when its URL is not http(s)', async ({ page }) => {
  const plain = { ...recipe('n'), based_on: null }
  const unsafe = { ...recipe('j'), based_on: { url: 'javascript:alert(1)', name: 'Smash burgers' } }
  await page.route(/\/api\/kitchen\/recipes\/n$/, (route) => route.fulfill({ json: plain }))
  await page.route(/\/api\/kitchen\/recipes\/j$/, (route) => route.fulfill({ json: unsafe }))
  await page.route(/\/api\/public\/share\/tok-n/, (route) => route.fulfill({ json: plain }))
  for (const [path, name] of [['/library/n', 'Recipe N'], ['/library/j', 'Recipe J'], ['/s/tok-n', 'Recipe N']]) {
    await page.goto(path)
    await expect(page.getByRole('heading', { name })).toBeVisible()
    await expect(page.getByTestId('based-on')).toHaveCount(0)
  }
})

test('a recipe from an uploaded video says so and names the file', async ({ page }) => {
  const uploaded = { ...recipe('u'), source_kind: 'upload', source_file_name: 'IMG_1234.MOV' }
  await page.route(/\/api\/kitchen\/recipes\/u$/, (route) => route.fulfill({ json: uploaded }))
  await page.goto('/library/u')
  await expect(page.getByTestId('upload-source')).toHaveText('From an uploaded video · IMG_1234.MOV')
})

test('copies the calendar feed link on a plain-HTTP LAN origin, and says so when it cannot', async ({ page, baseURL }) => {
  await stubExecCommand(page)
  await openIcsFeed(page, lanOrigin(baseURL))
  expect(await page.evaluate(() => [isSecureContext, 'clipboard' in navigator])).toEqual([false, false])

  await page.getByRole('button', { name: 'Copy', exact: true }).click()
  await expect(page.getByText('Copied', { exact: true })).toBeVisible()
  expect(await copied(page)).toEqual([ICS_URL])

  await page.evaluate(() => (window.__copyOk = false))
  await page.getByRole('button', { name: 'Copy', exact: true }).click()
  await expect(page.getByText('Could not copy. Select the link and copy it yourself.')).toBeVisible()
  await expect(page.getByRole('textbox')).toHaveValue(ICS_URL)
})

test('a failed recipe share link says so, and its toast keeps copying that recipe after moving on', async ({ page, baseURL }) => {
  const minted: string[] = []
  await page.route(/\/api\/kitchen\/recipes\/([ab])(\/share)?$/, (route) => {
    const [, id, share] = /\/recipes\/([ab])(\/share)?$/.exec(new URL(route.request().url()).pathname)!
    if (!share) return route.fulfill({ json: recipe(id) })
    minted.push(id)
    return route.fulfill({ json: { url: `/s/token-${id}`, token: `token-${id}` } })
  })
  const origin = lanOrigin(baseURL)
  const shareFrom = async (name: string) => {
    await expect(page.getByRole('heading', { name })).toBeVisible()
    await page.getByRole('button', { name: 'More actions' }).first().click()
    await page.getByRole('menuitem', { name: 'Copy share link' }).click()
  }
  await stubExecCommand(page)
  await page.goto(`${origin}/library/a`)
  await page.evaluate(() => (window.__copyOk = false))
  await shareFrom('Recipe A')
  const failure = page.locator('[data-sonner-toast]').filter({ hasText: 'Could not copy. Select the link and copy it yourself.' })
  await expect(failure).toContainText(`${origin}/s/token-a`)
  await expect(page.getByText('Share link copied')).toHaveCount(0)
  expect(minted).toEqual(['a'])

  await page.evaluate(() => {
    history.pushState(null, '', '/library/b')
    dispatchEvent(new PopStateEvent('popstate'))
  })
  await expect(page.getByRole('heading', { name: 'Recipe B' })).toBeVisible()
  await page.evaluate(() => Object.assign(window, { __copyOk: true, __copied: [] }))
  await failure.getByRole('button', { name: 'Copy', exact: true }).click()
  await expect.poll(() => copied(page)).toEqual([`${origin}/s/token-a`])
  expect(minted).toEqual(['a'])

  await shareFrom('Recipe B')
  await expect.poll(() => copied(page)).toEqual([`${origin}/s/token-a`, `${origin}/s/token-b`])
  expect(minted).toEqual(['a', 'b'])
})

test('cook mode on a plain-HTTP LAN origin says the screen may sleep, until dismissed', async ({ page, baseURL }) => {
  await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: recipe('a') }))
  await page.goto(`${lanOrigin(baseURL)}/library/a/cook`)
  expect(await page.evaluate(() => [isSecureContext, 'wakeLock' in navigator])).toEqual([false, false])

  const hint = page.getByRole('status').filter({ hasText: 'Browsers keep the screen on only over HTTPS or in the app.' })
  await expect(hint).toBeVisible()
  await expect(page.getByRole('button', { name: /Screen (stays on|may sleep)/ })).toHaveCount(0)
  await hint.getByRole('button', { name: 'Dismiss' }).click()
  await expect(hint).toHaveCount(0)
  await page.reload()
  await expect(page.getByRole('link', { name: 'Exit cook mode' })).toBeVisible()
  await expect(hint).toHaveCount(0)
})

for (const constructs of [false, true]) {
  test(`a timer that finishes while the page is hidden ${constructs ? 'notifies' : 'toasts when Notification throws'}`, async ({ page }) => {
    await page.addInitScript((ok) => {
      const attempts: string[] = []
      Object.assign(window, {
        __notified: attempts,
        // Android Chrome grants permission yet throws "Illegal constructor".
        Notification: Object.assign(function Notification(title: string) {
          attempts.push(title)
          if (!ok) throw new TypeError('Illegal constructor')
        }, { permission: 'granted' }),
      })
    }, constructs)
    const steps = [{ position: 1, section: '', text: 'Boil the eggs.', timers: [{ seconds: 5, max_seconds: null, label: '5 seconds' }], ingredient_refs: [] }]
    await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: { ...recipe('a'), steps } }))
    await page.clock.install()
    await page.goto('/library/a/cook')
    await page.getByTitle('Start timer').click()
    await page.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await page.clock.runFor(6000)

    await expect.poll(() => page.evaluate(() => window.__notified)).toEqual(['Timer done: 5 sec'])
    await expect(page.getByText('Timer done: 5 sec')).toHaveCount(constructs ? 0 : 1)
  })
}

test('a background tab leaves a waiting preview for when it is back', async ({ page }) => {
  const upload = {
    upload_id: 'u1', job_id: 'j1', output_target: 'Tandoor', best_image_index: 0, selected_image_index: 0, candidate_images: [],
    recipe: { '@context': 'https://schema.org', '@type': 'Recipe', url: '', name: 'Waiting Soup' },
  }
  await page.route(/\/api\/pending-uploads$/, (route) => route.fulfill({ json: { pending_uploads: [upload] } }))
  await startVisibility(page, 'hidden')
  const fetched = page.waitForResponse(/\/api\/pending-uploads$/)
  await page.goto('/')
  await fetched
  await expect(page.getByRole('heading', { name: 'Pick-a-Recipe' })).toBeVisible()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(page.locator('[data-sonner-toast]')).toHaveCount(0)
  await setVisibility(page, 'visible')
  await expect(page.getByRole('dialog', { name: 'Review recipe' })).toBeVisible()
})

test('signing out wipes the saved data on this device before leaving', async ({ page, context }) => {
  await context.route(/\/api\/kitchen\/recipes(\?.*)?$/, (route) => route.fulfill({ json: { items: [recipe('a')], total: 1, limit: 24, offset: 0 } }))
  await context.route(/\/logout$/, (route) => route.fulfill({ contentType: 'text/html', body: '<p>Signed out</p>' }))
  await page.goto('/library')
  await expect.poll(() => persistedQueries(page)).toContain('Recipe A')
  await page.evaluate(async () => {
    await (await caches.open('par-img-v1')).put('/api/kitchen/images/i1', new Response('jpeg'))
    await (await caches.open('unrelated')).put('/unrelated', new Response('kept'))
  })

  await page.locator('a[href="/logout"]').click()
  await expect(page.getByText('Signed out')).toBeVisible()
  expect(Object.keys(await offlineStore(page)).filter((key) => !key.startsWith('par:purge:'))).toEqual([])
  expect(await page.evaluate(() => localStorage.getItem(`par:lastUser:${location.origin}`))).toBeNull()
  const left = await page.evaluate(() => caches.keys())
  expect(left).toContain('unrelated')
  expect(left).not.toContain('par-img-v1')
})

test.describe('signing out with shopping edits not on the server', () => {
  const queued = async (page: Page) => Object.keys(await offlineStore(page)).filter((key) => key.endsWith('|shopping:queue'))

  test.beforeEach(async ({ context }) => {
    await context.route(/\/logout$/, (route) => route.fulfill({ contentType: 'text/html', body: '<p>Signed out</p>' }))
  })

  test('asks before discarding them, keeps them when the user stays, and never drops another user’s', async ({ page, context }) => {
    const synced = await stubShopping(context, () => 'unreachable')
    await page.goto('/shopping')
    await page.getByLabel('Oat milk').click()
    await expect(page.getByLabel('Oat milk')).toBeChecked()
    await expect(page.getByText('1 pending')).toBeVisible()

    await page.locator('a[href="/logout"]').click()
    const dialog = page.getByRole('alertdialog')
    await expect(dialog).toContainText('1 shopping list change has not reached the server yet')
    await dialog.getByRole('button', { name: 'Cancel' }).click()
    await expect(dialog).toHaveCount(0)
    await expect(page.getByText('1 pending')).toBeVisible()
    expect(await queued(page)).toHaveLength(1)
    // Kept from an earlier session on this device; sign-out counted only this user's edits.
    const others = `${new URL(page.url()).origin}|ann|shopping:queue`
    await seedOfflineStore(page, { [others]: [{ op: 'update', id: 1, patch: { checked: true }, client_ts: '2026-12-01T00:00:00Z' }] })

    await page.locator('a[href="/logout"]').click()
    await expect(page.getByRole('alertdialog')).toContainText('1 shopping list change has not reached the server yet')
    await page.getByRole('button', { name: 'Discard and log out' }).click()
    await expect(page.getByText('Signed out')).toBeVisible()
    expect(Object.keys(await offlineStore(page)).filter((key) => !key.startsWith('par:purge:'))).toEqual([others])
    expect(synced).toEqual([])
  })

  test('sends them first when the server can be reached, and then just signs out', async ({ page, context }) => {
    let server: 'ok' | 'unreachable' = 'unreachable'
    const synced = await stubShopping(context, () => server)
    await page.goto('/shopping')
    await page.getByLabel('Oat milk').click()
    await expect(page.getByLabel('Oat milk')).toBeChecked()
    await expect(page.getByText('1 pending')).toBeVisible()

    server = 'ok'
    await page.locator('a[href="/logout"]').click()
    await expect(page.getByText('Signed out')).toBeVisible()
    expect(synced).toEqual([[expect.objectContaining({ op: 'update', id: 1, patch: { checked: true } })]])
  })
})

test('emptying a shopping list asks first, and does nothing when the user cancels', async ({ page, context }) => {
  await stubShopping(context)
  const cleared: unknown[] = []
  await context.route(/\/api\/kitchen\/shopping\/clear$/, (route) => {
    cleared.push(route.request().postDataJSON())
    return route.fulfill({ json: { removed: 1 } })
  })
  await page.goto('/shopping')
  await expect(page.getByLabel('Oat milk')).toBeVisible()

  await page.getByRole('button', { name: 'More actions' }).first().click()
  await page.getByRole('menuitem', { name: 'Empty this list' }).click()
  const dialog = page.getByRole('alertdialog', { name: 'Empty “Weekly”?' })
  await dialog.getByRole('button', { name: 'Cancel' }).click()
  await expect(dialog).toHaveCount(0)
  expect(cleared).toEqual([])

  await page.getByRole('button', { name: 'More actions' }).first().click()
  await page.getByRole('menuitem', { name: 'Empty this list' }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Empty this list' }).click()
  await expect.poll(() => cleared).toEqual([{ list_id: 1, all: true }])
})

test.describe('the PWA worker', () => {
  const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=', 'base64')
  const imageCache = (page: Page) => `par-img-v1:${new URL(page.url()).origin}|cook`
  const cachedPaths = (page: Page, cache: string) =>
    page.evaluate(async (name) => (await (await caches.open(name)).keys()).map((r) => new URL(r.url).pathname), cache)

  /** Loads the library once the worker controls the page, with the confirmed user already known to it. */
  async function openUnderWorker(page: Page) {
    await page.goto('/library')
    // Installing the precache can take longer than an expect.poll under load.
    await page.evaluate(async () => {
      await navigator.serviceWorker.ready
      if (!navigator.serviceWorker.controller) {
        await new Promise((resolve) => navigator.serviceWorker.addEventListener('controllerchange', resolve, { once: true }))
      }
    })
    await expect.poll(async () => Object.keys(await offlineStore(page))).toContain(`par:scope:${new URL(page.url()).origin}`)
    await page.reload()
  }

  test.beforeEach(async ({ context }) => {
    await context.route(/\/api\/kitchen\/recipes(\?.*)?$/, (route) =>
      route.fulfill({ json: { items: [{ ...recipe('a'), image_url: '/api/kitchen/images/i1' }], total: 1, limit: 24, offset: 0 } }))
    await context.route(/\/api\/kitchen\/images\/i1$/, (route) => route.fulfill({ contentType: 'image/png', body: PNG }))
  })

  test('reloads offline with the saved library and this user’s cached recipe images', async ({ page, context }) => {
    await openUnderWorker(page)
    await expect.poll(() => cachedPaths(page, imageCache(page))).toEqual(['/api/kitchen/images/i1'])
    await expect.poll(() => persistedQueries(page)).toContain('Recipe A')

    await context.setOffline(true)
    const image = page.waitForResponse((response) => response.url().endsWith('/api/kitchen/images/i1'))
    await page.reload()
    await expect(page.getByRole('heading', { name: 'Recipe A' })).toBeVisible()
    const served = await image
    expect([served.status(), served.fromServiceWorker()]).toEqual([200, true])
  })

  test('keeps no API answer and leaves sign-in routes to the network', async ({ page, context }) => {
    await context.route(/\/(auth|api\/mobile)\//, (route) => route.fulfill({ json: { ok: true } }))
    await openUnderWorker(page)
    const viaWorker: string[] = []
    page.on('response', (response) => {
      const { pathname } = new URL(response.url())
      if (response.fromServiceWorker() && /^\/(api|auth)\//.test(pathname) && !pathname.startsWith('/api/kitchen/images/')) viaWorker.push(pathname)
    })
    await page.evaluate(async (paths) => {
      for (const path of paths) await fetch(path)
    }, ['/api/kitchen/recipes', '/api/kitchen/shopping/lists', '/api/me', '/api/mobile/web-session', '/auth/app-session?code=c1&next=/', '/auth/refresh'])
    const handoff = await page.goto('/auth/app-session?code=c2&next=/')
    expect([handoff?.fromServiceWorker(), await handoff?.json()]).toEqual([false, { ok: true }])

    await page.goto('/library')
    const cached = await page.evaluate(async () => (await Promise.all((await caches.keys()).map(async (name) =>
      (await (await caches.open(name)).keys()).map((r) => new URL(r.url).pathname)))).flat())
    expect(cached.filter((path) => /^\/(api|auth)\//.test(path) && !path.startsWith('/api/kitchen/images/'))).toEqual([])
    expect(viaWorker).toEqual([])
  })

  test('does not keep an image that arrives after a purge', async ({ page, context }) => {
    let release = () => {}
    const held = new Promise<void>((resolve) => (release = resolve))
    let reached = false
    await context.route(/\/api\/kitchen\/images\/slow$/, async (route) => {
      reached = true
      await held
      await route.fulfill({ contentType: 'image/png', body: PNG })
    })
    await openUnderWorker(page)
    // Settled, so the page's own identity check cannot write the scope back after the test removes it.
    await page.waitForLoadState('networkidle')
    const fetching = page.evaluate(() => fetch('/api/kitchen/images/slow').then((response) => response.status))
    await expect.poll(() => reached).toBe(true)
    // What a purge does to the worker's view, without leaving the page.
    await page.evaluate((key) => new Promise<void>((resolve, reject) => {
      const opened = indexedDB.open('pick-a-recipe', 1)
      opened.onsuccess = () => {
        const tx = opened.result.transaction('kv', 'readwrite')
        tx.objectStore('kv').delete(key)
        tx.oncomplete = () => resolve()
        tx.onabort = () => reject(tx.error)
      }
    }), `par:scope:${new URL(page.url()).origin}`)
    release()
    expect(await fetching).toBe(200)
    await page.waitForLoadState('networkidle')
    expect(await cachedPaths(page, imageCache(page))).not.toContain('/api/kitchen/images/slow')
  })
})
