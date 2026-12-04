import { devices } from '@playwright/test'

import { expectLinkProposal, expectProposal, openToastAction, sent, visits } from '../fixtures.ts'
import { DETAIL, RECIPE, RECIPE_ID, callsTo, expect, test } from './fixtures.ts'

test.describe('recipe', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto(DETAIL)
    await expect(page.getByRole('heading', { name: RECIPE.name })).toBeVisible()
  })

  test('Library link', async ({ page }) => {
    await expectLinkProposal(page, page.getByRole('link', { name: 'Library', exact: true }), '/library')
  })

  test('Cook link carries the serving count', async ({ page }) => {
    await expectLinkProposal(page, page.getByRole('link', { name: 'Cook mode' }), `${DETAIL}/cook?servings=4`)
  })

  test('shopping toast', async ({ page, calls }) => {
    const before = (await visits(page)).length
    await page.getByRole('button', { name: 'Add all to shopping list' }).click()
    await expect(page.getByText('Added 2 items')).toBeVisible()
    expect(callsTo(calls, 'POST', '/api/kitchen/shopping/generate').map((r) => r.postDataJSON())).toEqual([{ recipe_id: RECIPE_ID, servings: 4 }])
    expect(await visits(page)).toHaveLength(before)
    await expectProposal(page, '/shopping', () => openToastAction(page, 'Added 2 items', 'Shopping list', 1))
  })

  test('Add to plan and Edit are proposed to the shell, which presents them as sheets', async ({ page }) => {
    await expectLinkProposal(page, page.getByRole('link', { name: 'Add to plan' }), `${DETAIL}/plan?servings=4`)
    await page.getByRole('button', { name: 'More actions' }).click()
    // A menu item, not a link: choosing it proposes the visit the way AppLink does.
    await expectProposal(page, `${DETAIL}/edit`, () => page.getByRole('menuitem', { name: 'Edit' }).click())
    await expect(page.getByRole('dialog')).toHaveCount(0)
  })

  test('confirmed delete', async ({ page, calls }) => {
    await page.getByRole('button', { name: 'More actions' }).click()
    await page.getByRole('menuitem', { name: 'Delete' }).click()
    await expectProposal(page, '/library', () => page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click())
    expect(callsTo(calls, 'DELETE', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(1)
  })

  test('delete proposes the visit only after the server answers', async ({ page }) => {
    let release = () => {}
    const held = new Promise<void>((resolve) => { release = resolve })
    let deleting = false
    await page.route(`**/api/kitchen/recipes/${RECIPE_ID}`, async (route) => {
      if (route.request().method() !== 'DELETE') return route.fallback()
      deleting = true
      await held
      await route.fulfill({ json: { status: 'deleted' } })
    })
    await page.getByRole('button', { name: 'More actions' }).click()
    await page.getByRole('menuitem', { name: 'Delete' }).click()
    const before = (await visits(page)).length
    await page.getByRole('alertdialog').getByRole('button', { name: 'Delete' }).click()
    await expect.poll(() => deleting).toBe(true)
    expect(await visits(page)).toHaveLength(before)
    release()
    await expect.poll(async () => (await visits(page)).length).toBe(before + 1)
  })
})

test.describe('a modal route in its sheet', () => {
  test('edit renders as the whole screen and saving closes the sheet onto the recipe', async ({ page, calls }) => {
    await page.goto(`${DETAIL}/edit`)
    const name = page.getByLabel('Name', { exact: true })
    await expect(name).toHaveValue(RECIPE.name)
    await expect(page.getByRole('dialog')).toHaveCount(0)
    // No autoFocus in the app: route focus reaches the sheet's h1 and no keyboard pops up.
    await expect(page.getByRole('heading', { level: 1 })).toBeFocused()
    await expect(name).not.toBeFocused()
    await expect(page.getByRole('textbox', { name: 'Tags' })).toBeVisible()
    await expect.poll(async () => (await sent(page, 'page', 'title')).map((m) => m.data.title)).toContain('Edit recipe')
    await name.fill('Tomato soup, roasted')
    await page.getByRole('button', { name: 'Save' }).click()
    await expect.poll(() => visits(page)).toEqual([{ path: DETAIL, action: 'replace' }])
    expect(callsTo(calls, 'PATCH', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(1)
    expect(new URL(page.url()).pathname).toBe(`${DETAIL}/edit`)
  })

  test('cancelling the edit closes the sheet without saving', async ({ page, calls }) => {
    await page.goto(`${DETAIL}/edit`)
    await expect(page.getByLabel('Name', { exact: true })).toHaveValue(RECIPE.name)
    await page.getByRole('button', { name: 'Cancel' }).click()
    await expect.poll(() => visits(page)).toEqual([{ path: DETAIL, action: 'replace' }])
    expect(callsTo(calls, 'PATCH', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(0)
  })

  test('add to plan takes the serving count from the URL and closes the sheet once added', async ({ page, calls }) => {
    await page.goto(`${DETAIL}/plan?servings=2`)
    await expect(page.getByLabel('Servings')).toHaveValue('2')
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await page.getByRole('button', { name: 'Add', exact: true }).click()
    await expect.poll(() => visits(page)).toEqual([{ path: DETAIL, action: 'replace' }])
    expect(callsTo(calls, 'POST', '/api/kitchen/plan').map((r) => r.postDataJSON())).toEqual([expect.objectContaining({ servings: 2 })])
  })
})

test.describe('a modal route in its sheet at the pop level (bridge 2)', () => {
  test.use({ userAgent: `${devices['Pixel 7'].userAgent} PickARecipeApp/100 (android; bridge 2)` })

  test('saving the edit pops the sheet', async ({ page, calls }) => {
    await page.goto(`${DETAIL}/edit`)
    await expect(page.getByLabel('Name', { exact: true })).toHaveValue(RECIPE.name)
    await page.getByRole('button', { name: 'Save' }).click()
    await expect.poll(() => visits(page)).toEqual([{ path: DETAIL, action: 'pop' }])
    expect(callsTo(calls, 'PATCH', `/api/kitchen/recipes/${RECIPE_ID}`)).toHaveLength(1)
  })

  test('cancelling the plan pops the sheet', async ({ page }) => {
    await page.goto(`${DETAIL}/plan?servings=2`)
    await expect(page.getByLabel('Servings')).toHaveValue('2')
    await page.getByRole('button', { name: 'Cancel' }).click()
    await expect.poll(() => visits(page)).toEqual([{ path: DETAIL, action: 'pop' }])
  })

  test("a serving count out of range falls back to the recipe's, or the plan limit", async ({ page }) => {
    await page.goto(`${DETAIL}/plan?servings=-3`)
    await expect(page.getByLabel('Servings')).toHaveValue(String(RECIPE.base_servings))
    await page.goto(`${DETAIL}/plan?servings=250`)
    await expect(page.getByLabel('Servings')).toHaveValue('100')
  })
})

test.describe('cook mode', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto(`${DETAIL}/cook?servings=4`)
    await expect(page.getByText('Simmer the tomatoes.')).toBeVisible()
  })

  test('exit icon', async ({ page }) => {
    await expectLinkProposal(page, page.getByRole('link', { name: 'Exit cook mode' }), DETAIL)
  })

  test('Escape', async ({ page }) => {
    await expectProposal(page, DETAIL, () => page.keyboard.press('Escape'))
  })

  test.describe('finished', () => {
    test.beforeEach(async ({ page }) => {
      await page.getByRole('button', { name: 'Finish' }).click()
      await expect(page.getByText('Enjoy your meal!')).toBeVisible()
    })

    test('Back to recipe', async ({ page }) => {
      await expectLinkProposal(page, page.getByRole('link', { name: 'Back to recipe' }), DETAIL)
    })

    test('mark cooked', async ({ page, calls }) => {
      await expectProposal(page, DETAIL, () => page.getByRole('button', { name: 'Mark cooked' }).click())
      expect(callsTo(calls, 'POST', `/api/kitchen/recipes/${RECIPE_ID}/cooked`).map((r) => r.postDataJSON())).toEqual([{ servings: 4 }])
    })

    test('a failed mark cooked stays on the screen', async ({ page }) => {
      await page.route(`**/api/kitchen/recipes/${RECIPE_ID}/cooked`, (route) =>
        route.fulfill({ status: 500, json: { error: 'Could not save the cook log' } }))
      const before = (await visits(page)).length
      await page.getByRole('button', { name: 'Mark cooked' }).click()
      await expect(page.getByText('Could not save the cook log')).toBeVisible()
      expect(await visits(page)).toHaveLength(before)
    })
  })
})

test.describe('cook mode at the pop level (bridge 2)', () => {
  test.use({ userAgent: `${devices['Pixel 7'].userAgent} PickARecipeApp/100 (android; bridge 2)` })

  test.beforeEach(async ({ page }) => {
    await page.goto(`${DETAIL}/cook?servings=4`)
    await expect(page.getByText('Simmer the tomatoes.')).toBeVisible()
  })

  // One exit per test: the screen leaves at most once, so a second exit on the same page proposes nothing.
  test('exit icon pops back to the recipe', async ({ page }) => {
    await expectLinkProposal(page, page.getByRole('link', { name: 'Exit cook mode' }), DETAIL, 'pop')
  })

  test('Escape pops back to the recipe', async ({ page }) => {
    await expectProposal(page, DETAIL, () => page.keyboard.press('Escape'), 'pop')
  })

  test('a second exit on the same screen proposes nothing', async ({ page }) => {
    await expectLinkProposal(page, page.getByRole('link', { name: 'Exit cook mode' }), DETAIL, 'pop')
    const before = (await visits(page)).length
    await page.keyboard.press('Escape')
    await expect.poll(async () => (await sent(page, 'app', 'visitProposed')).length, { timeout: 1000 }).toBe(before)
  })

  test('Back to recipe pops back to the recipe', async ({ page }) => {
    await page.getByRole('button', { name: 'Finish' }).click()
    await expectLinkProposal(page, page.getByRole('link', { name: 'Back to recipe' }), DETAIL, 'pop')
  })

  test('mark cooked pops back to the recipe', async ({ page, calls }) => {
    await page.getByRole('button', { name: 'Finish' }).click()
    await expectProposal(page, DETAIL, () => page.getByRole('button', { name: 'Mark cooked' }).click(), 'pop')
    expect(callsTo(calls, 'POST', `/api/kitchen/recipes/${RECIPE_ID}/cooked`)).toHaveLength(1)
  })
})

test("Escape on cook mode's ingredients closes only the sheet", async ({ page }) => {
  await page.goto(`${DETAIL}/cook?servings=4`)
  await page.getByRole('button', { name: 'Ingredients', exact: true }).click()
  const sheet = page.getByRole('dialog', { name: 'Ingredients' })
  await expect(sheet).toBeVisible()
  const before = (await visits(page)).length
  await page.keyboard.press('Escape')
  await expect(sheet).toHaveCount(0)
  expect(await visits(page)).toHaveLength(before)
  await expectProposal(page, DETAIL, () => page.keyboard.press('Escape'))
})

test.describe('planner', () => {
  test.beforeEach(async ({ page }) => {
    await page.goto('/planner')
    await expect(page.getByRole('link', { name: RECIPE.name })).toBeVisible()
  })

  test('recipe link', async ({ page }) => {
    await expectLinkProposal(page, page.getByRole('link', { name: RECIPE.name }), DETAIL)
  })

  test('shopping toast', async ({ page, calls }) => {
    const before = (await visits(page)).length
    await page.getByRole('button', { name: 'Add week to shopping list' }).click()
    await expect(page.getByText('Added 2 items from the plan')).toBeVisible()
    expect(callsTo(calls, 'POST', '/api/kitchen/shopping/generate').map((r) => r.postDataJSON())).toEqual([
      { start: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), end: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/) },
    ])
    expect(await visits(page)).toHaveLength(before)
    await expectProposal(page, '/shopping', () => openToastAction(page, 'Added 2 items from the plan', 'Shopping list', 1))
  })
})

test('shopping empty state links to the planner', async ({ page }) => {
  await page.goto('/shopping')
  await expect(page.getByText('Nothing to buy')).toBeVisible()
  await expectLinkProposal(page, page.getByRole('link', { name: 'Meal planner' }), '/planner')
})
