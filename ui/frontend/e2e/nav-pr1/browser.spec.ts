import type { Page } from '@playwright/test'

import { openToastAction } from '../fixtures.ts'
import { expect, test } from './fixtures.ts'

const expectAt = (page: Page, path: string) => expect(page).toHaveURL((url) => url.pathname === path)

test.afterEach(async ({ page }) => {
  expect(await page.evaluate(() => window.__sent)).toEqual([])
})

test('a slotted Library link navigates in place, with Back and Forward', async ({ page }) => {
  await page.goto('/library')
  await page.getByRole('main').getByRole('link', { name: 'Cook log' }).click()
  await expectAt(page, '/cook-log')
  await expect(page.getByRole('main').getByRole('heading', { name: 'Cook log', level: 2 })).toBeVisible()
  await page.goBack()
  await expectAt(page, '/library')
  await page.goForward()
  await expectAt(page, '/cook-log')
})

test('retrying a job opens the new job, with Back and Forward', async ({ page }) => {
  await page.goto('/jobs/jf')
  await page.getByRole('button', { name: 'Retry' }).click()
  await expectAt(page, '/jobs/j-new')
  await expect(page.getByRole('main').getByText('Job j-new', { exact: true })).toBeVisible()
  await page.goBack()
  await expectAt(page, '/jobs/jf')
  await page.goForward()
  await expectAt(page, '/jobs/j-new')
})

test('Import reviews a staged batch inline, without the options route', async ({ page, api }) => {
  await page.goto('/import')
  await page.getByRole('tab', { name: 'JSON' }).click()
  await page.getByPlaceholder('{"@type": "Recipe", ...}').fill('[{"@type": "Recipe"}]')
  await page.getByRole('main').getByRole('button', { name: 'Import', exact: true }).click()
  await expect(page.getByText('Review 2 recipes')).toBeVisible()
  await expectAt(page, '/import')
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByRole('tab', { name: 'JSON' })).toBeVisible()
  expect(api.count('GET /api/kitchen/import/staged/:token')).toBe(0)
})

test("Import's duplicate toast still opens the recipe after the job navigation", async ({ page, api }) => {
  api.on('POST /api/kitchen/import/url', { pipeline: true, duplicate_of: 'r1' })
  await page.goto('/import')
  await page.getByPlaceholder('https://').fill('https://video.example/v1')
  await page.getByRole('main').getByRole('button', { name: 'Import', exact: true }).click()
  await expectAt(page, '/jobs/j7')
  await openToastAction(page, 'This link is already in your library', 'Open')
  await expectAt(page, '/library/r1')
  await expect(page.getByRole('main').getByRole('heading', { name: 'Tomato soup', level: 2 })).toBeVisible()
  await page.goBack()
  await expectAt(page, '/jobs/j7')
  await page.goBack()
  await expectAt(page, '/import')
  await page.goForward()
  await expectAt(page, '/jobs/j7')
})

test('Home prefills a shared link and auto-starts it exactly once', async ({ page, api }) => {
  const shared = 'https://video.example/v2'
  await page.goto(`/?url=${encodeURIComponent(shared)}`)
  await expect(page.getByPlaceholder(/^Paste URL here/)).toHaveValue(shared)
  await page.waitForLoadState('networkidle')
  expect(api.count('POST /api/jobs')).toBe(0)

  await page.goto(`/?url=${encodeURIComponent(shared)}&auto=1`)
  await expect.poll(() => api.count('POST /api/jobs')).toBe(1)
  await page.waitForLoadState('networkidle')
  expect(api.bodies('POST /api/jobs')).toEqual([{ url: shared }])
})
