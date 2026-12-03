import { devices, type Page } from '@playwright/test'

import { expect, open, sent, test } from '../fixtures.ts'

const locale = (page: Page) => page.evaluate(() => ({ lang: document.documentElement.lang, dir: document.documentElement.dir }))
const reported = async (page: Page) => (await sent(page, 'app', 'localeChanged')).map((m) => ({ lang: m.data.lang, dir: m.data.dir }))

test.describe('at bridge 1', () => {
  test('?lang=he starts in Hebrew and nothing reports the locale', async ({ page }) => {
    await open(page, '/?lang=he')
    expect(await locale(page)).toEqual({ lang: 'he', dir: 'rtl' })
    expect(await reported(page)).toEqual([])
  })

  test('a language saved by a browser session does not override the WebView language, and the app saves none', async ({ page }) => {
    await page.addInitScript(() => {
      if (!sessionStorage.getItem('seeded')) localStorage.setItem('lang', 'he')
      sessionStorage.setItem('seeded', '1')
    })
    await open(page, '/')
    expect(await locale(page)).toEqual({ lang: 'en', dir: 'ltr' })
    await page.evaluate(() => localStorage.removeItem('lang'))
    await page.goto('/?lang=he')
    await expect(page.locator('html')).toHaveAttribute('lang', 'he')
    expect(await page.evaluate(() => localStorage.getItem('lang'))).toBeNull()
  })

  test('there is no language toggle', async ({ page }) => {
    await open(page, '/')
    await expect(page.getByRole('button', { name: 'Change language' })).toHaveCount(0)
  })
})

test.describe('at bridge 2', () => {
  test.use({ userAgent: `${devices['Pixel 7'].userAgent} PickARecipeApp/100 (android; bridge 2)` })

  test('reports the locale once after the first render, and follows the language event live', async ({ page }) => {
    await open(page, '/')
    await expect.poll(() => reported(page)).toEqual([{ lang: 'en', dir: 'ltr' }])
    await page.evaluate(() => window.__par?.emit('language', { lang: 'he' }))
    await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
    expect(await locale(page)).toEqual({ lang: 'he', dir: 'rtl' })
    await expect.poll(() => reported(page)).toEqual([{ lang: 'en', dir: 'ltr' }, { lang: 'he', dir: 'rtl' }])
  })

  test('ignores a language event it does not know', async ({ page }) => {
    await open(page, '/?lang=he')
    await expect.poll(() => reported(page)).toEqual([{ lang: 'he', dir: 'rtl' }])
    await page.evaluate(() => {
      window.__par?.emit('language', { lang: 'fr' })
      window.__par?.emit('language', {})
    })
    expect(await locale(page)).toEqual({ lang: 'he', dir: 'rtl' })
    expect(await reported(page)).toHaveLength(1)
  })
})
