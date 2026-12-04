import { expect, setVisibility, startVisibility, test } from '../fixtures.ts'

const done = {
  source_type: 'history', job_id: null, url: 'https://example.com/soup', video_title: 'Tomato soup', status: 'success',
  error_message: null, created_at: '2026-01-01T00:00:00', updated_at: '2026-01-01T00:00:00', can_manage: true, id: 1,
  recipe_name: 'Tomato soup', recipe_data: { name: 'Tomato soup' }, thumbnail_path: null, thumbnail_data: null,
  output_target: 'library', progress: null, current_stage: null, stage_message: null,
}

test('the re-upload menu follows the targets set up in another tab', async ({ page }) => {
  let targets = ['library']
  await page.route(/\/api\/me$/, (route) => route.fulfill({
    json: { user: 'cook', is_admin: true, auth_mode: 'local', local_auth_enabled: true, upload_targets: targets },
  }))
  await page.route(/\/api\/tasks\?/, (route) => route.fulfill({ json: { tasks: [], counts: {} } }))
  await page.route(/\/api\/recipes(\?|$)/, (route) => route.fulfill({ json: { items: [done], total: 1, limit: 300, offset: 0 } }))
  await startVisibility(page, 'visible')
  await page.goto('/tasks')

  const more = page.getByRole('button', { name: 'More' }).first()
  await more.click()
  await expect(page.getByRole('menuitem', { name: 'View recipe' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Re-upload' })).toHaveCount(0)
  await page.keyboard.press('Escape')

  // Settings saved Mealie's URL and token while this tab was off screen; within the session's staleTime.
  targets = ['library', 'mealie']
  const refetched = page.waitForRequest(/\/api\/me$/)
  await setVisibility(page, 'hidden')
  await setVisibility(page, 'visible')
  await refetched

  await expect(async () => {
    await more.click()
    await expect(page.getByRole('menuitem', { name: 'Re-upload' })).toBeVisible({ timeout: 1000 })
  }).toPass()
  await page.getByRole('menuitem', { name: 'Re-upload' }).hover()
  await expect(page.getByRole('menuitem', { name: 'Mealie' })).toBeVisible()
  await expect(page.getByRole('menuitem', { name: 'Tandoor' })).toHaveCount(0)
})
