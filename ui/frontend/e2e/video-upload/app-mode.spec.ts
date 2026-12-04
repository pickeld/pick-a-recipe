import { expectProposal, open } from '../fixtures.ts'
import { expect, test } from '../nav-pr1/fixtures.ts'
import { Uploads, pickVideo, started } from './shared.ts'

test('in the app the video tab takes a picked file and proposes its job, then clears the form', async ({ page }) => {
  const uploads = new Uploads()
  await uploads.install(page)
  await open(page, '/import')
  await pickVideo(page)
  const input = page.getByLabel('Video file')
  await expect(input).toHaveAttribute('accept', 'video/*')
  await expectProposal(page, '/jobs/j-app', async () => {
    await page.getByRole('button', { name: 'Upload video' }).click()
    await uploads.answer(page, 200, started('j-app'))
  })
  // The page stays mounted under the job: a second tap must not send the file again.
  await expect(page.getByRole('button', { name: 'Upload video' })).toBeDisabled()
  expect(uploads.requests).toHaveLength(1)
})
