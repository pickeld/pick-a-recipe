import type { Page, Route } from '@playwright/test'

import en from '../../src/locales/en.ts'
import he from '../../src/locales/he.ts'
import { expect, open, test } from '../fixtures.ts'

const STAMP = new Date(Date.now() - 5 * 60_000).toISOString()
// A 1x1 JPEG: enough for the picker to draw a tile.
const PIXEL = '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/wAALCAABAAEBAREA/8QAFAABAAAAAAAAAAAAAAAAAAAACf/EABQQAQAAAAAAAAAAAAAAAAAAAAD/2gAIAQEAAD8AKp//2Q=='

const job = {
  id: 'j1', url: 'https://example.com/v', status: 'awaiting_approval', video_title: 'Soup', progress: 90,
  current_stage: null, stage_message: null, queue_position: null, error_message: null, pending_upload_id: 'u1',
  created_at: STAMP, updated_at: STAMP,
}

const upload = {
  upload_id: 'u1', job_id: 'j1', recipe: { '@context': 'https://schema.org', '@type': 'Recipe', url: 'https://example.com/v', name: 'Soup' }, output_target: 'Tandoor',
  best_image_index: 0, selected_image_index: 0, candidate_images: [{ index: 0, data: PIXEL, path: '/f0.jpg', is_best: true }],
}

const PHOTO = { name: 'mine.png', mimeType: 'image/png', buffer: Buffer.from('not checked by the mock') }

/** Opens /tasks with one row awaiting approval; own-photo POSTs are held for the test to answer. */
async function openApproval(page: Page): Promise<{ held: Route[] }> {
  const held: Route[] = []
  await page.route(/\/api\/tasks(\?|$)/, (route) => route.fulfill({ json: { tasks: [job], counts: {} } }))
  await page.route(/\/api\/recipes(\?|$)/, (route) => route.fulfill({ json: { items: [], total: 0, limit: 300, offset: 0 } }))
  await page.route(/\/api\/pending-uploads\/u1$/, (route) => route.fulfill({ json: upload }))
  await page.route(/\/api\/pending-uploads\/u1\/image$/, (route) => { held.push(route) })
  await open(page, '/tasks')
  return { held }
}

test.describe('en-US', () => {
  test.use({ locale: 'en-US' })

  test('Approve and Confirm wait for an own photo still uploading', async ({ page }) => {
    const { held } = await openApproval(page)
    const approve = page.getByRole('button', { name: en.tasks.approve, exact: true })
    await expect(approve).toBeEnabled()

    // In the row: Approve would open the review with the old choice.
    await page.locator('input[type=file]').first().setInputFiles(PHOTO)
    await expect.poll(() => held.length).toBe(1)
    await expect(approve).toBeDisabled()
    await held[0].fulfill({ status: 201, json: { index: 1, data: PIXEL, path: '/own.jpg', is_best: false } })
    await expect(approve).toBeEnabled()

    // In the review dialog: Confirm would publish the old choice.
    await approve.click()
    const dialog = page.getByRole('dialog', { name: en.tasks.reviewTitle })
    const confirm = dialog.getByRole('button', { name: en.tasks.confirmUpload })
    await expect(confirm).toBeEnabled()
    await dialog.locator('input[type=file]').setInputFiles(PHOTO)
    await expect.poll(() => held.length).toBe(2)
    await expect(confirm).toBeDisabled()
    await held[1].fulfill({ status: 201, json: { index: 2, data: PIXEL, path: '/own2.jpg', is_best: false } })
    await expect(confirm).toBeEnabled()
  })
})

test.describe('he-IL', () => {
  test.use({ locale: 'he-IL' })

  test('a refused photo is explained in Hebrew, not with the server text', async ({ page }) => {
    const { held } = await openApproval(page)
    await page.locator('input[type=file]').first().setInputFiles(PHOTO)
    await expect.poll(() => held.length).toBe(1)
    await held[0].fulfill({ status: 409, json: { error: 'This recipe cannot take more photos', code: 'too_many_photos' } })
    await expect(page.getByText(he.tasks.ownPhotoTooMany)).toBeVisible()
    await expect(page.getByText('This recipe cannot take more photos')).toHaveCount(0)

    await page.locator('input[type=file]').first().setInputFiles(PHOTO)
    await expect.poll(() => held.length).toBe(2)
    await held[1].abort('failed')
    await expect(page.getByText(he.tasks.ownPhotoFailed)).toBeVisible()
  })
})
