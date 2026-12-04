import { expect, test } from '../nav-pr1/fixtures.ts'
import { Uploads, pickVideo, started } from './shared.ts'

test('uploads a video with its title and caption, shows progress, and opens the job', async ({ page }) => {
  const uploads = new Uploads()
  await uploads.install(page)
  await page.goto('/import')
  await pickVideo(page)
  await expect(page.getByTestId('video-file-size')).toHaveText('1 MB')
  await page.getByLabel('Title (optional)').fill('Pasta night')
  await page.getByLabel('Caption (optional)').fill('200 g pasta #dinner')
  await page.getByRole('button', { name: 'Upload video' }).click()

  await expect(page.getByTestId('video-upload-progress')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Cancel' })).toBeVisible()
  await uploads.answer(page, 200, started('j-up'))
  await expect(page).toHaveURL((url) => url.pathname === '/jobs/j-up')

  const [request] = uploads.requests
  expect(request.method()).toBe('POST')
  expect(uploads.keys()[0]).toMatch(/^upload-[0-9a-f]{32}$/)
  const body = request.postDataBuffer()!.toString('latin1')
  expect(request.headers()['content-type']).toMatch(/^multipart\/form-data; boundary=/)
  expect(body).toContain('name="title"\r\n\r\nPasta night')
  expect(body).toContain('name="text"\r\n\r\n200 g pasta #dinner')
  expect(body).toContain('name="video"; filename="IMG_1234.MOV"')
})

test('a busy server is retried after Retry-After with the same key', async ({ page }) => {
  const uploads = new Uploads()
  await uploads.install(page)
  await page.goto('/import')
  await pickVideo(page)
  await page.getByRole('button', { name: 'Upload video' }).click()
  await uploads.answer(page, 503, { error: 'Other uploads are still arriving', code: 'busy' }, { 'Retry-After': '1' })
  await expect(page.getByTestId('video-upload-error')).toContainText('The server is busy with other uploads.')
  await uploads.answer(page, 200, started('j-busy'))
  await expect(page).toHaveURL((url) => url.pathname === '/jobs/j-busy')
  expect(uploads.keys()).toHaveLength(2)
  expect(uploads.keys()[1]).toBe(uploads.keys()[0])
})

test('too many uploads waits out Retry-After, then a retry keeps the key; a new file gets a new one', async ({ page }) => {
  const uploads = new Uploads()
  await uploads.install(page)
  await page.goto('/import')
  await pickVideo(page)
  await page.getByRole('button', { name: 'Upload video' }).click()
  await uploads.answer(page, 429, { error: 'Wait', code: 'too_many_uploads' }, { 'Retry-After': '2' })
  const error = page.getByTestId('video-upload-error')
  await expect(error).toContainText('Wait for your other uploaded videos to finish.')
  await expect(error).toContainText(/You can try again in [12] seconds?\./)
  const retry = page.getByRole('button', { name: 'Try again' })
  await expect(retry).toBeDisabled()
  await expect(retry).toBeEnabled({ timeout: 5000 })
  await retry.click()
  await uploads.answer(page, 415, { error: 'Only video', code: 'unsupported_type' })
  await expect(error).toHaveText('Only MP4, MOV, 3GP, WebM and MKV videos can be imported.')
  expect(uploads.keys()[1]).toBe(uploads.keys()[0])

  await pickVideo(page, 'other.mp4')
  await page.getByRole('button', { name: 'Upload video' }).click()
  await uploads.answer(page, 422, { error: 'Too long', code: 'too_long' })
  await expect(error).toHaveText('The video is longer than 20 minutes.')
  expect(uploads.keys()[2]).not.toBe(uploads.keys()[0])
})

test('a file over the server\'s limit is refused before sending, and cancel stops an upload', async ({ page, api }) => {
  api.on('GET /api/jobs/upload', { max_bytes: 50 * 1024 * 1024, max_seconds: 600 })
  const uploads = new Uploads()
  await uploads.install(page)
  await page.goto('/import')
  await page.getByRole('tab', { name: 'Video' }).click()
  await expect(page.getByText('up to 50 MB and 10 minutes')).toBeVisible()
  // A real file over the limit is too heavy for a test; the panel reads only name and size.
  await page.getByLabel('Video file').evaluate((input) => {
    Object.defineProperty(input, 'files', { value: [{ name: 'huge.mp4', size: 60 * 1024 * 1024 }], configurable: true })
    input.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await expect(page.getByTestId('video-file-size')).toHaveText('This video is 60 MB; the limit is 50 MB.')
  await expect(page.getByRole('button', { name: 'Upload video' })).toBeDisabled()
  await page.getByLabel('Video file').evaluate((input) => { delete (input as { files?: unknown }).files })

  await pickVideo(page)
  await page.getByRole('button', { name: 'Upload video' }).click()
  await expect.poll(() => uploads.requests.length).toBe(1)
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByRole('button', { name: 'Upload video' })).toBeEnabled()
  await expect(page.getByTestId('video-upload-error')).toHaveCount(0)
  expect(uploads.requests).toHaveLength(1)
})

test('a 413 says the server\'s limit, and a bare 413 blames the proxy', async ({ page }) => {
  const uploads = new Uploads()
  await uploads.install(page)
  await page.goto('/import')
  await pickVideo(page)
  const error = page.getByTestId('video-upload-error')
  await page.getByRole('button', { name: 'Upload video' }).click()
  await uploads.answer(page, 413, { error: 'Too large', code: 'too_large', max_bytes: 10 * 1024 * 1024 })
  await expect(error).toHaveText('The video, or its title or caption, is larger than this server accepts. The limit on this server is 10 MB.')
  await expect(page.getByTestId('video-file-size')).toHaveText('1 MB')

  await page.getByRole('button', { name: 'Try again' }).click()
  await uploads.answer(page, 413, '<html><body>413 Request Entity Too Large</body></html>')
  await expect(error).toHaveText('The video is larger than the server’s proxy accepts. Try a shorter or smaller video.')
})

test('the video tab is in Hebrew too', async ({ page }) => {
  await page.goto('/import?lang=he')
  await page.getByRole('tab', { name: 'סרטון' }).click()
  await expect(page.getByRole('button', { name: 'העלאת סרטון' })).toBeDisabled()
})
