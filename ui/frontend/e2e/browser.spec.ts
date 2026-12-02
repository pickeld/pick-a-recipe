import type { Page } from '@playwright/test'

import { ICS_URL, expect, openIcsFeed, recipe, test } from './fixtures.ts'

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
    const steps = [{ position: 1, section: '', text: 'Boil the eggs.', timers: [{ seconds: 5, max_seconds: null, label: 'Eggs' }], ingredient_refs: [] }]
    await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: { ...recipe('a'), steps } }))
    await page.clock.install()
    await page.goto('/library/a/cook')
    await page.getByTitle('Start timer').click()
    await page.evaluate(() => {
      Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await page.clock.runFor(6000)

    await expect.poll(() => page.evaluate(() => window.__notified)).toEqual(['Timer done: Eggs'])
    await expect(page.getByText('Timer done: Eggs')).toHaveCount(constructs ? 0 : 1)
  })
}
