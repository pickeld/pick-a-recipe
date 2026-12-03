import { devices, type Page } from '@playwright/test'

import { expectLinkProposal, expectProposal, lastOverlayState, open, openToastAction, visits } from '../fixtures.ts'
import { expect, test } from './fixtures.ts'

test('Library proposes its toolbar links, a recipe card and a created recipe', async ({ page }) => {
  await open(page, '/library')
  const main = page.getByRole('main')
  await expectLinkProposal(page, main.getByRole('link', { name: 'Cook log' }), '/cook-log')
  await expectLinkProposal(page, main.getByRole('link', { name: 'Import', exact: true }), '/import')
  await expectLinkProposal(page, main.getByRole('link', { name: /Tomato soup/ }), '/library/r1')

  await main.getByRole('button', { name: 'New recipe' }).click()
  const editor = page.getByRole('dialog', { name: 'New recipe' })
  await editor.getByLabel('Name', { exact: true }).fill('Toast')
  await editor.getByLabel('Ingredients', { exact: true }).fill('1 slice bread')
  await expectProposal(page, '/library/r9', () => editor.getByRole('button', { name: 'Save' }).click())
  // The page stays mounted in app mode, so the editor must close on its own.
  await expect(editor).toBeHidden()
})

test('Cook Log proposes the most cooked and history recipes', async ({ page }) => {
  await open(page, '/cook-log')
  await expectLinkProposal(page, page.getByRole('link', { name: 'Pea risotto' }), '/library/r3')
  await expectLinkProposal(page, page.getByRole('link', { name: 'Lentil stew' }), '/library/r2')
})

test('Home proposes the job card and both Tasks links', async ({ page }) => {
  await open(page, '/')
  await expectLinkProposal(page, page.getByRole('link', { name: 'Queued pasta' }), '/jobs/j1')
  await expectLinkProposal(page, page.getByRole('link', { name: 'View', exact: true }), '/tasks')
  await expectLinkProposal(page, page.getByRole('link', { name: 'View All Tasks' }), '/tasks')
})

test('a job proposes its toolbar links and the retried job', async ({ page, api }) => {
  await open(page, '/jobs/jf')
  await expectLinkProposal(page, page.getByRole('link', { name: 'Home' }), '/')
  await expectLinkProposal(page, page.getByRole('link', { name: 'Tasks' }), '/tasks')
  await expectProposal(page, '/jobs/j-new', () => page.getByRole('button', { name: 'Retry' }).click())
  expect(api.bodies('POST /api/jobs/retry')).toEqual([{ url: 'https://video.example/jf' }])
})

test('a missing job proposes Go home', async ({ page }) => {
  await open(page, '/jobs/missing')
  await expectLinkProposal(page, page.getByRole('link', { name: 'Go home' }), '/')
})

test('/jobs redirects home without proposing a visit', async ({ page }) => {
  await page.goto('/jobs')
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { name: 'Pick-a-Recipe' })).toBeVisible()
  expect(await visits(page)).toEqual([])
})

test('Tasks proposes the retried job', async ({ page, api }) => {
  await open(page, '/tasks')
  await expectProposal(page, '/jobs/j-new', () => page.getByRole('button', { name: 'Retry' }).click())
  expect(api.bodies('POST /api/jobs/retry')).toEqual([{ url: 'https://video.example/old', history_id: 41 }])
})

async function stageJson(page: Page): Promise<void> {
  await page.getByRole('tab', { name: 'JSON' }).click()
  await page.getByPlaceholder('{"@type": "Recipe", ...}').fill('[{"@type": "Recipe"}]')
  await page.getByRole('main').getByRole('button', { name: 'Import', exact: true }).click()
}

test('Import proposes the duplicate and a single committed recipe', async ({ page }) => {
  await open(page, '/import')
  await stageJson(page)
  await expectLinkProposal(page, page.getByRole('link', { name: 'Already in library' }), '/library/r1')
  await expectProposal(page, '/library/r5', () => page.getByRole('button', { name: 'Add 1 recipe' }).click())
})

for (const ids of [[], ['r5', 'r6']]) {
  test(`Import stays put after committing ${ids.length} recipes`, async ({ page, api }) => {
    api.on('POST /api/kitchen/import/commit', { imported: ids.length, ids, skipped: 0, failed: [] })
    await open(page, '/import')
    await stageJson(page)
    await page.getByRole('button', { name: 'Add 1 recipe' }).click()
    await expect(page.getByText(`Imported ${ids.length} recipes`)).toBeVisible()
    expect(await visits(page)).toEqual([])
    await expect(page).toHaveURL(/\/import$/)
  })
}

test.describe('import options in a sheet (bridge 2)', () => {
  test.use({ userAgent: `${devices['Pixel 7'].userAgent} PickARecipeApp/100 (android; bridge 2)` })

  test('staging an import proposes the options sheet instead of the inline review', async ({ page }) => {
    await open(page, '/import')
    await expectProposal(page, '/import/t1/options', () => stageJson(page))
    await expect(page.getByRole('button', { name: 'Add 1 recipe' })).toHaveCount(0)
  })

  test('the sheet loads the batch by token and opens a single committed recipe', async ({ page, api }) => {
    await open(page, '/import/t1/options')
    await expect(page.getByRole('heading', { name: 'Import options' })).toBeVisible()
    await expect(page.getByText('Soup again')).toBeVisible()
    await expectProposal(page, '/library/r5', () => page.getByRole('button', { name: 'Add 1 recipe' }).click())
    expect(api.bodies('POST /api/kitchen/import/commit')).toEqual([expect.objectContaining({ token: 't1', indexes: [1] })])
  })

  for (const ids of [[], ['r5', 'r6']]) {
    test(`committing ${ids.length} recipes pops the sheet`, async ({ page, api }) => {
      api.on('POST /api/kitchen/import/commit', { imported: ids.length, ids, skipped: 0, failed: [] })
      await open(page, '/import/t1/options')
      await expectProposal(page, '/import', () => page.getByRole('button', { name: 'Add 1 recipe' }).click(), 'pop')
    })
  }

  test('Cancel pops the sheet without committing', async ({ page, api }) => {
    await open(page, '/import/t1/options')
    await expectProposal(page, '/import', () => page.getByRole('button', { name: 'Cancel' }).click(), 'pop')
    expect(api.count('POST /api/kitchen/import/commit')).toBe(0)
  })

  test('a spent or unknown token says so and closes', async ({ page }) => {
    await open(page, '/import/gone/options')
    await expect(page.getByText('This import is no longer available. Start it again.')).toBeVisible()
    await expectProposal(page, '/import', () => page.getByRole('button', { name: 'Close' }).click(), 'pop')
  })
})

test('Import proposes the pipeline job, then the duplicate from its toast', async ({ page, api }) => {
  api.on('POST /api/kitchen/import/url', { pipeline: true, duplicate_of: 'r1' })
  await open(page, '/import')
  await page.getByPlaceholder('https://').fill('https://video.example/v1')
  await expectProposal(page, '/jobs/j7', () => page.getByRole('main').getByRole('button', { name: 'Import', exact: true }).click())
  await expectProposal(page, '/library/r1', () => openToastAction(page, 'This link is already in your library', 'Open'))
  expect(api.bodies('POST /api/jobs')).toEqual([{ url: 'https://video.example/v1' }])
})

test.describe('Sous Chef', () => {
  // A CSS locator: an open draft editor marks the panel aria-hidden, which role queries skip.
  const panel = (page: Page) => page.locator('[role="dialog"][aria-label="Sous Chef"]')

  async function suggest(page: Page): Promise<void> {
    await open(page, '/')
    await page.getByRole('button', { name: 'Ask Sous Chef' }).click()
    await panel(page).getByRole('button', { name: 'Find recipes' }).click()
    await expect(panel(page).getByText('Try this')).toBeVisible()
  }

  for (const [kind, id] of [['the picked', 'r1'], ['an extra', 'r3']]) {
    test(`${kind} card proposes its recipe and closes the panel`, async ({ page }) => {
      await suggest(page)
      if (kind === 'an extra') await panel(page).getByText('1 more match').click()
      await expectLinkProposal(page, panel(page).getByRole('link', { name: new RegExp(id === 'r1' ? 'Tomato soup' : 'Pea risotto') }), `/library/${id}`)
      await expect(panel(page)).toBeHidden()
      await expect.poll(() => lastOverlayState(page)).toEqual({ open: false })
    })
  }

  test('a modified click neither proposes nor closes the panel', async ({ page }) => {
    await suggest(page)
    const url = page.url()
    const before = (await visits(page)).length
    await panel(page).getByRole('link', { name: /Tomato soup/ }).click({ modifiers: ['ControlOrMeta'] })
    expect(await visits(page)).toHaveLength(before)
    await expect(panel(page)).toBeVisible()
    expect(page.url()).toBe(url)
  })

  test('saving an invented draft proposes the recipe and closes the panel', async ({ page }) => {
    await open(page, '/')
    await page.getByRole('button', { name: 'Ask Sous Chef' }).click()
    await panel(page).getByRole('button', { name: 'Invent a new recipe' }).first().click()
    const editor = page.getByRole('dialog', { name: 'Sous Chef’s recipe' })
    await expectProposal(page, '/library/r8', () => editor.getByRole('button', { name: 'Save to library' }).click())
    await expect(editor).toBeHidden()
    await expect(panel(page)).toBeHidden()
    await expect.poll(() => lastOverlayState(page)).toEqual({ open: false })
  })
})
