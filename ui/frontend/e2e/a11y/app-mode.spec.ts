import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'

import { open } from '../fixtures.ts'
import { expect, test } from '../nav-pr1/fixtures.ts'
import { RECIPE } from '../nav-pr2/fixtures.ts'

// WCAG 2.1 A and AA, the level the app aims for.
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']

const ITEM = {
  id: 1, list_id: 1, food: 'Oat milk', quantity: '1', unit: 'l', aisle: 'dairy', checked: false, excluded: false,
  position: 0, note: '', sources: [], manual: true, updated_at: '2026-12-01T10:00:00Z',
}
const entry = (date: string) => ({
  id: 7, date, slot: 'dinner', position: 0, recipe_id: RECIPE.id, title: RECIPE.name, custom_title: '', servings: 4,
  recipe_servings: 4, total_minutes: null, image_url: null, leftover_of: null, note: '', per_serving: null, created_by: 'cook',
})

type Screen = { name: string; path: string; ready?: string; disableRules?: string[] }

/**
 * Screens a signed-in cook reaches in the app, each with enough data to render its real content. Sign-in is
 * left out: the app never shows /login in the WebView, it signs in natively.
 */
const SCREENS: Screen[] = [
  { name: 'extract', path: '/', ready: 'Queued pasta' },
  { name: 'library', path: '/library', ready: 'Tomato soup' },
  { name: 'recipe', path: `/library/${RECIPE.id}`, ready: RECIPE.name },
  { name: 'cook mode', path: `/library/${RECIPE.id}/cook`, ready: 'Simmer the tomatoes.' },
  { name: 'shopping', path: '/shopping', ready: 'Oat milk' },
  // A plan entry card is a dnd-kit draggable (role="button") that holds the recipe link and its menu button.
  // Fixing it needs a design decision (a separate drag handle), so only this rule is off, and only here.
  { name: 'planner', path: '/planner', ready: RECIPE.name, disableRules: ['nested-interactive'] },
  { name: 'tasks', path: '/tasks' },
  { name: 'settings', path: '/settings' },
]

async function expectNoViolations(page: Page, { ready, disableRules = [] }: Screen): Promise<void> {
  if (ready) await expect(page.getByText(ready).first()).toBeVisible()
  // Let queries settle and entry transitions finish, so contrast is measured on the final colours.
  await page.waitForLoadState('networkidle')
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished.catch(() => undefined))))
  const { violations } = await new AxeBuilder({ page }).withTags(TAGS).disableRules(disableRules).analyze()
  const summary = violations.map((v) => ({ rule: v.id, impact: v.impact, targets: v.nodes.map((n) => n.target.join(' ')) }))
  expect(summary).toEqual([])
}

test.beforeEach(async ({ api }) => {
  api
    .on('GET /api/kitchen/recipes/:id', RECIPE)
    .on('GET /api/kitchen/shopping/lists', { lists: [{ id: 1, name: 'Weekly', open_items: 1 }] })
    .on('GET /api/kitchen/shopping', { list_id: 1, aisles: ['dairy'], groups: [{ aisle: 'dairy', items: [ITEM] }], checked: [], excluded: [] })
    .on('GET /api/kitchen/plan', ({ url }: { url: URL }) => ({ entries: [entry(url.searchParams.get('start') ?? '')], nutrition: {} }))
})

// The app picks the page language from the WebView locale, so the Hebrew runs set it the same way. A ?lang=
// query would not do: a screen that keeps its filters in the URL (the library) rewrites it, and open() waits for
// the exact path it loaded.
for (const [lang, locale] of [['en', 'en-US'], ['he', 'he-IL']]) {
  test.describe(`in ${lang}`, () => {
    test.use({ locale })

    for (const screen of SCREENS) {
      test(`${screen.name} has no WCAG 2.1 AA violations`, async ({ page }) => {
        await open(page, screen.path)
        await expect(page.locator('html')).toHaveAttribute('lang', lang)
        await expectNoViolations(page, screen)
      })
    }
  })
}

test.describe('in dark theme', () => {
  test.use({ colorScheme: 'dark' })

  for (const screen of SCREENS) {
    test(`${screen.name} has no WCAG 2.1 AA violations`, async ({ page }) => {
      await open(page, screen.path)
      await expect(page.locator('html')).toHaveClass(/\bdark\b/)
      await expectNoViolations(page, screen)
    })
  }
})
