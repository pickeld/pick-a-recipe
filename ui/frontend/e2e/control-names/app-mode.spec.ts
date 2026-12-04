import { devices, type Page } from '@playwright/test'

import { DETAIL, RECIPE, expect, test } from '../nav-pr2/fixtures.ts'

const appUa = (bridge: number) => `${devices['Pixel 7'].userAgent} PickARecipeApp/100 (android; bridge ${bridge})`

const timer = (id: string, label: string, seconds: number) =>
  ({ id, label, recipe: RECIPE.name, endsAt: Date.now() + seconds * 1000, duration: seconds, done: false })

/** The app owns timers in app mode: it reports them with `timersChanged`. */
const report = (page: Page, timers: ReturnType<typeof timer>[], revision: number) =>
  page.evaluate(([list, rev]) => window.__par?.emit('timersChanged', { timers: list, revision: rev }), [timers, revision] as const)

test.describe('at bridge 2', () => {
  test.use({ userAgent: appUa(2) })

  test('the native menu trigger keeps its name: no popup or toggle state for TalkBack to read instead', async ({ page }) => {
    await page.goto(DETAIL)
    const more = page.getByRole('button', { name: 'More actions' })
    await expect(more).toBeVisible()
    await expect(more).not.toHaveAttribute('aria-haspopup')
    await expect(more).not.toHaveAttribute('aria-expanded')
  })

  test('recipe controls and sections have names, and the sections are h2 under the h1', async ({ page }) => {
    await page.goto(DETAIL)
    await expect(page.getByRole('heading', { level: 1, name: RECIPE.name })).toBeVisible()
    // A switch with a stable name: TalkBack says the state change, which a swapped label didn't reliably.
    const favorite = page.getByRole('switch', { name: 'Favorite', exact: true })
    await expect(favorite).toBeVisible()
    await expect(favorite).toHaveAttribute('aria-checked', 'false')
    await expect(favorite).not.toHaveAttribute('aria-pressed')
    await expect(page.getByRole('textbox', { name: 'Private notes' })).toBeVisible()
    for (const name of ['Ingredients', 'Steps', 'Nutrition']) await expect(page.getByRole('heading', { level: 2, name, exact: true })).toBeVisible()
  })

  test('cook mode progress has a value, timers speak by the minute, and focus stays in the tray on dismiss', async ({ page }) => {
    await page.goto(`${DETAIL}/cook?servings=4`)
    // The WebView's root node takes the document title: the screen's name alone.
    await expect(page).toHaveTitle('Cook mode')
    const progress = page.getByRole('progressbar', { name: 'Progress through the recipe' })
    await expect(progress).toHaveAttribute('aria-valuenow', '0')
    // Radix's own value text: the name is spoken from aria-label (the app copies it back on API 36+), so not twice.
    await expect(progress).toHaveAttribute('aria-valuetext', '0%')

    const both = [timer('t1', 'Simmer', 600), timer('t2', 'Rest', 30)]
    await report(page, both, 1)
    const tray = page.locator('[data-timer-tray]')
    await expect(tray.getByText('10 minutes left')).toBeAttached()
    await expect(tray.getByText('Under a minute left')).toBeAttached()
    await expect(tray.getByText(/^\d+:\d\d$/).first()).toHaveAttribute('aria-hidden', 'true')

    await tray.getByRole('button', { name: 'Dismiss' }).first().click()
    // Focus moves only once the app confirms the timer is gone.
    await report(page, [both[1]], 2)
    await expect(page.locator('[data-timer-id="t2"] [data-dismiss]')).toBeFocused()

    await tray.getByRole('button', { name: 'Dismiss' }).click()
    await report(page, [], 3)
    await expect(tray).toHaveCount(0)
    await expect(page.locator('body')).not.toBeFocused()
    // Cook mode's h1 sits in its header, outside <main>; focus goes there, never to <main> itself.
    expect(await page.evaluate(() => document.activeElement?.tagName)).toBe('H1')
  })
})
