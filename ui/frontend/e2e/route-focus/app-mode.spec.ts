import { expect, open, recipe, setVisibility, startVisibility, test } from '../fixtures.ts'

const announcer = '#route-announcer'

test.describe('the first screen of a WebView document', () => {
  test('moves focus to its h1 and says the title once', async ({ page }) => {
    await open(page, '/settings')
    await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeFocused()
    await expect(page.locator(announcer)).toHaveText('')
  })

  test('waits for a screen whose h1 comes with its data', async ({ page }) => {
    await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: recipe('a') }))
    await open(page, '/library/a/cook')
    await expect(page.getByRole('heading', { level: 1, name: 'Recipe A' })).toBeFocused()
    // The native toolbar shows "Cook mode": TalkBack says the h1 alone.
    await expect(page.locator(announcer)).toHaveText('')
  })

  test('a recipe names the document after itself, not "Library"', async ({ page }) => {
    await page.route(/\/api\/kitchen\/recipes\/a$/, (route) => route.fulfill({ json: recipe('a') }))
    await open(page, '/library/a')
    await expect(page.getByRole('heading', { level: 1, name: 'Recipe A' })).toBeFocused()
    await expect(page).toHaveTitle('Recipe A')
    await expect(page.locator(announcer)).toHaveText('')
  })

  test('waits until the standby WebView is shown', async ({ page }) => {
    await startVisibility(page, 'hidden')
    await open(page, '/settings')
    const heading = page.getByRole('heading', { level: 1, name: 'Settings' })
    await expect(heading).toBeVisible()
    await expect(heading).not.toBeFocused()
    await setVisibility(page, 'visible')
    await expect(heading).toBeFocused()
  })
})

test.describe('in Hebrew', () => {
  test.use({ locale: 'he-IL' })

  test('the first screen also says its title once', async ({ page }) => {
    await open(page, '/settings')
    await expect(page.getByRole('heading', { level: 1, name: 'הגדרות' })).toBeFocused()
    await expect(page.locator(announcer)).toHaveText('')
  })
})

test('a job screen has its h1 from the first frame, before the job loads', async ({ page }) => {
  await page.route(/\/api\/jobs\/j1$/, () => {})
  await open(page, '/settings')
  await page.evaluate(() => window.__par?.emit('navigate', { path: '/jobs/j1' }))
  await expect(page.getByRole('heading', { level: 1, name: 'Job progress' })).toBeFocused()
  await expect(page.locator(announcer)).toHaveText('')
})

test('a screen without an h1 announces its title and leaves main unfocused', async ({ page }) => {
  // A recipe that never loads keeps its skeleton, with no h1.
  await page.route(/\/api\/kitchen\/recipes\/a$/, () => {})
  await open(page, '/settings')
  await page.evaluate(() => window.__par?.emit('navigate', { path: '/library/a' }))
  await expect(page.locator(announcer)).toHaveText('Library')
  await expect(page.getByRole('main')).not.toBeFocused()
  expect(await page.evaluate(() => document.querySelector('main')?.hasAttribute('tabindex'))).toBe(false)
})

test('the Sous Chef button comes after the screen in reading order', async ({ page }) => {
  await open(page, '/settings')
  const after = await page.evaluate(() => {
    const main = document.querySelector('main')
    const bubble = document.querySelector('button[aria-label="Ask Sous Chef"]')
    return !!main && !!bubble && Boolean(main.compareDocumentPosition(bubble) & Node.DOCUMENT_POSITION_FOLLOWING) && !main.contains(bubble)
  })
  expect(after).toBe(true)
})
