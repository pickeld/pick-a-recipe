import { NATIVE_REPLIES, sent } from '../fixtures.ts'
import { declareComponents } from '../step-video/shared.ts'
import { DETAIL, RECIPE, expect, test } from '../nav-pr2/fixtures.ts'
import { COOK_LABEL, COOK_PATH } from './shared.ts'

test.describe('an app with downloads', () => {
  test.use({ nativeReplies: { ...NATIVE_REPLIES, 'download.save': { ok: true } } })

  test('hands the Cooklang export to the app, as the JSON export', async ({ page }) => {
    await declareComponents(page, ['page', 'toast', 'download'])
    await page.goto(DETAIL)
    await expect(page.getByRole('heading', { name: RECIPE.name })).toBeVisible()
    let browserDownloads = 0
    page.on('download', () => { browserDownloads += 1 })

    for (const label of ['Export JSON', COOK_LABEL]) {
      await page.getByRole('button', { name: 'More actions' }).click()
      await page.getByRole('menuitem', { name: label }).click()
    }
    const origin = new URL(page.url()).origin
    await expect.poll(async () => (await sent(page, 'download', 'save')).map((m) => m.data.url)).toEqual([
      `${origin}/api/kitchen/recipes/${RECIPE.id}/export`,
      `${origin}${COOK_PATH}`,
    ])
    await expect(page.getByText('The file could not be saved.')).toHaveCount(0)
    expect(browserDownloads).toBe(0)
  })
})
