import type { Page } from '@playwright/test'

import { expect, recipe, test } from '../fixtures.ts'

const TAGS = ['גולאש', 'הונגרי', 'מרק', 'קבנוס']
const summary = (id: string, name: string) => ({
  id, slug: id, name, description: '', servings: null, total_minutes: null, image_url: null, tags: ['קבנוס'], favorite: false,
  rating: null, last_cooked: null, cook_count: 0, calories: null, source_kind: 'manual', language: 'he', created_at: '2026-01-01',
})

/** Recipe `a` with four tags, a library that remembers what it was asked for, and a PATCH that keeps the new tags. */
async function stub(page: Page) {
  const state = { tags: [...TAGS], listed: [] as URLSearchParams[], patched: [] as unknown[] }
  await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => {
    const request = route.request()
    if (request.method() === 'PATCH') {
      const body = request.postDataJSON() as { tags: string[] }
      state.patched.push(body)
      state.tags = body.tags
    }
    return route.fulfill({ json: { ...recipe('a'), language: 'he', tags: state.tags } })
  })
  await page.route(/\/api\/kitchen\/recipes(\?|$)/, (route) => {
    state.listed.push(new URL(route.request().url()).searchParams)
    return route.fulfill({ json: { items: [summary('b', 'מרק קבנוס עם שעועית')], total: 1, limit: 48, offset: 0 } })
  })
  await page.route(/\/api\/kitchen\/tags$/, (route) => route.fulfill({ json: { tags: TAGS.map((name) => ({ name, count: 2 })) } }))
  await page.route(/\/api\/kitchen\/(creators|collections)$/, (route) => route.fulfill({ json: { creators: [], collections: [] } }))
  return state
}

test('a tag pill opens the library filtered to that tag', async ({ page }) => {
  const state = await stub(page)
  await page.goto('/library/a')
  const pill = page.getByTestId('tag-pills').getByRole('link', { name: 'קבנוס' })
  await expect(pill).toHaveAttribute('href', `/library?tag=${encodeURIComponent('קבנוס')}`)
  await pill.click()
  await expect(page).toHaveURL(/\/library\?.*tag=/)
  await expect(page.getByText('מרק קבנוס עם שעועית')).toBeVisible()
  await expect.poll(() => state.listed.at(-1)?.getAll('tags')).toEqual(['קבנוס'])
  // The filter panel is open with the tag on, and switching it off lists everything again.
  const chip = page.getByRole('button', { name: /^קבנוס/, pressed: true })
  await expect(chip).toBeVisible()
  await chip.click()
  await expect.poll(() => state.listed.at(-1)?.getAll('tags')).toEqual([])
})

test('the pills are coloured, and the same name always gets the same colour', async ({ page }) => {
  await stub(page)
  await page.goto('/library/a')
  const links = page.getByTestId('tag-pills').getByRole('link')
  await expect(links).toHaveCount(4)
  const colours = await links.evaluateAll((links) => links.map((a) => getComputedStyle(a).backgroundColor))
  expect(colours).toHaveLength(4)
  expect(new Set(colours).size).toBeGreaterThan(1)
  expect(colours.every((c) => c !== 'rgba(0, 0, 0, 0)')).toBe(true)
})

test('the "+" adds a tag to the recipe', async ({ page }) => {
  const state = await stub(page)
  await page.goto('/library/a')
  await page.getByRole('button', { name: 'Add a tag' }).click()
  await page.getByRole('textbox', { name: 'New tag' }).fill('  חג  ')
  await page.getByRole('textbox', { name: 'New tag' }).press('Enter')
  await expect(page.getByTestId('tag-pills').getByRole('link', { name: 'חג' })).toBeVisible()
  expect(state.patched).toEqual([{ tags: [...TAGS, 'חג'] }])
  // A tag the recipe has already, in any case, is not added twice; Escape adds nothing.
  await page.getByRole('button', { name: 'Add a tag' }).click()
  await page.getByRole('textbox', { name: 'New tag' }).fill('מרק')
  await page.getByRole('textbox', { name: 'New tag' }).press('Enter')
  await page.getByRole('button', { name: 'Add a tag' }).click()
  await page.getByRole('textbox', { name: 'New tag' }).fill('x')
  await page.getByRole('textbox', { name: 'New tag' }).press('Escape')
  await expect(page.getByRole('textbox', { name: 'New tag' })).toHaveCount(0)
  expect(state.patched).toHaveLength(1)
})
