import type { Page } from '@playwright/test'

import { expect, test } from '../fixtures.ts'

const RULES = {
  q: '', tags: [], exclude_tags: [], exclude_ingredients: [], max_minutes: null,
  min_rating: 4, favorites: false, creator: null, source_kind: 'video', sort: 'rating',
}

const summary = (id: string, name: string) => ({
  id, slug: id, name, description: '', servings: null, total_minutes: null, image_url: null, tags: [], favorite: false,
  rating: 5, last_cooked: null, cook_count: 0, calories: null, source_kind: 'video', language: 'en', created_at: '2026-01-01',
})

type Calls = { listed: URLSearchParams[]; created: unknown[]; patched: unknown[]; deleted: number }

/** A library with one recipe and a collections endpoint that keeps what the page saves. */
async function stubLibrary(page: Page): Promise<Calls> {
  const calls: Calls = { listed: [], created: [], patched: [], deleted: 0 }
  const collections: Record<string, unknown>[] = []
  await page.route(/\/api\/kitchen\/recipes(\?|$)/, (route) => {
    calls.listed.push(new URL(route.request().url()).searchParams)
    return route.fulfill({ json: { items: [summary('r1', 'Beef lasagne')], total: 1, limit: 48, offset: 0 } })
  })
  await page.route(/\/api\/kitchen\/tags$/, (route) => route.fulfill({ json: { tags: [] } }))
  await page.route(/\/api\/kitchen\/creators$/, (route) => route.fulfill({ json: { creators: [{ name: 'Nonna Kitchen', count: 1 }] } }))
  await page.route(/\/api\/kitchen\/collections(\/\d+)?$/, (route) => {
    const request = route.request()
    if (request.method() === 'GET') return route.fulfill({ json: { collections } })
    if (request.method() === 'POST') {
      const body = request.postDataJSON() as { name: string; filter: Record<string, unknown> }
      calls.created.push(body)
      collections.push({ id: 7, name: body.name, description: '', count: 1, image_url: null, smart: true, filter: body.filter })
      return route.fulfill({ status: 201, json: { id: 7 } })
    }
    if (request.method() === 'PATCH') {
      const body = request.postDataJSON() as Record<string, unknown>
      calls.patched.push(body)
      Object.assign(collections[0], body)
      return route.fulfill({ json: { status: 'ok' } })
    }
    calls.deleted += 1
    collections.splice(0)
    return route.fulfill({ json: { status: 'deleted' } })
  })
  return calls
}

async function pick(page: Page, label: string, option: string): Promise<void> {
  await page.getByRole('combobox', { name: label }).click()
  await page.getByRole('option', { name: option, exact: true }).click()
}

/** Filters the library to videos rated 4 and up, by rating, and saves that as "Top videos". */
async function saveTopVideos(page: Page): Promise<void> {
  await page.goto('/library')
  await page.getByRole('button', { name: 'Filters' }).click()
  await pick(page, 'Minimum rating', 'Rating 4+')
  await pick(page, 'Source', 'Video')
  await pick(page, 'Sort', 'Rating')
  await page.getByRole('button', { name: 'Save as smart collection' }).click()
  const dialog = page.getByRole('dialog', { name: 'New smart collection' })
  await dialog.getByRole('textbox', { name: 'Collection name' }).fill('Top videos')
  await dialog.getByRole('button', { name: 'Save', exact: true }).click()
}

test('saves the current filter as a smart collection and opens it on its rules', async ({ page }) => {
  const calls = await stubLibrary(page)
  await saveTopVideos(page)

  await expect.poll(() => calls.created).toEqual([{ name: 'Top videos', description: '', filter: RULES }])
  const bar = page.getByRole('region', { name: 'Top videos' })
  await expect(bar).toBeVisible()
  await expect(bar.getByRole('listitem')).toHaveText(['Rating 4+', 'Source: Video', 'Sorted by: Rating'])
  await expect(page).toHaveURL(/collection=7/)
  // The rules live on the server: the page asks for the collection, not for the filters again.
  await expect.poll(() => {
    const last = calls.listed.at(-1)
    return last && [last.get('collection'), last.get('min_rating'), last.get('source'), last.get('sort')]
  }).toEqual(['7', null, null, 'rating'])
})

test('an old link with a kosher filter keeps its other filters and drops that one', async ({ page }) => {
  const calls = await stubLibrary(page)
  await page.goto('/library?kosher=dairy&min_rating=4')
  await expect.poll(() => calls.listed.at(-1)?.get('min_rating')).toBe('4')
  expect(calls.listed.some((p) => p.has('kosher'))).toBe(false)
  await expect(page).not.toHaveURL(/kosher/)
})

test('a link opens a smart collection in its own order, and its rules can be edited and it deleted', async ({ page }) => {
  const calls = await stubLibrary(page)
  await saveTopVideos(page)
  await expect(page.getByRole('region', { name: 'Top videos' })).toBeVisible()

  await page.goto('/library?collection=7')
  const bar = page.getByRole('region', { name: 'Top videos' })
  await expect(bar).toBeVisible()
  await expect.poll(() => calls.listed.at(-1)?.get('sort')).toBe('rating')

  await bar.getByRole('button', { name: 'Edit rules' }).click()
  await expect(page.getByText('Editing the rules of “Top videos”')).toBeVisible()
  await pick(page, 'Minimum rating', 'Rating 5+')
  await page.getByRole('button', { name: 'Save rules' }).click()
  await expect.poll(() => calls.patched).toEqual([{ filter: { ...RULES, min_rating: 5 } }])
  await expect(bar.getByRole('listitem').first()).toHaveText('Rating 5+')

  await bar.getByRole('button', { name: 'Delete', exact: true }).click()
  await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click()
  await expect.poll(() => calls.deleted).toBe(1)
  await expect(bar).toBeHidden()
})
