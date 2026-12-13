import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'

const STATUS = {
  auth_mode: 'oidc', local_auth_enabled: false, sso_enabled: false, sso_provider_name: 'SSO',
  setup_required: false, mobile_auth_enabled: false, auth_disabled: false, email_auth: true,
}

// The preview server proxies /login to the backend, so hand the browser the built shell for it.
async function serveLoginShell(page: Page) {
  const shell = readFileSync(new URL('../dist/index.html', import.meta.url), 'utf8')
  await page.route(/\/login$/, (route) => route.fulfill({ contentType: 'text/html', body: shell }))
}

test('email code sign-in: ask, mistype, then enter the right code', async ({ page }) => {
  const asked: string[] = []
  const tried: string[] = []
  await page.route('**/api/auth/status', (route) => route.fulfill({ json: STATUS }))
  await page.route('**/cloud/auth/request', async (route) => {
    asked.push(route.request().postDataJSON().email)
    await route.fulfill({ json: { ok: true, resend_in: 2, code_length: 6 } })
  })
  await page.route('**/cloud/auth/verify', async (route) => {
    const { code } = route.request().postDataJSON()
    tried.push(code)
    if (code === '123456') await route.fulfill({ json: { ok: true, new_account: true, free_import: 'available' } })
    else await route.fulfill({ status: 400, json: { error: 'The code is wrong.', code: 'invalid_code' } })
  })
  // After a good code the page reloads to "/": serve an empty shell so the test can end there.
  await page.route('**/api/me', (route) => route.fulfill({ status: 401, json: { error: 'Not authenticated' } }))

  await serveLoginShell(page)
  await page.goto('/login')
  await expect(page.getByRole('button', { name: 'Email me a code' })).toBeVisible()

  // A malformed address never reaches the server.
  await page.getByLabel('Email').fill('not-an-email')
  await page.getByRole('button', { name: 'Email me a code' }).click()
  await expect(page.getByRole('alert')).toHaveText('Enter a valid email address.')
  expect(asked).toEqual([])

  await page.getByLabel('Email').fill('Pick.Eld+x@gmail.com')
  await page.getByRole('button', { name: 'Email me a code' }).click()
  await expect(page.getByText('Pick.Eld+x@gmail.com')).toBeVisible()
  expect(asked).toEqual(['Pick.Eld+x@gmail.com'])
  await expect(page.getByRole('button', { name: /Send again in/ })).toBeDisabled()

  // The sixth digit sends the code on its own; pasting with spaces works.
  await page.getByLabel('Code').fill('654 321')
  await expect(page.getByRole('alert')).toContainText('wrong or has expired')
  expect(tried).toEqual(['654321'])

  await expect(page.getByRole('button', { name: 'Send a new code' })).toBeEnabled({ timeout: 5000 })
  await page.screenshot({ path: 'test-results/email-sign-in-code.png' })

  await page.getByLabel('Code').fill('123456')
  await expect.poll(() => tried).toEqual(['654321', '123456'])
})

test('without the extension the login page is unchanged', async ({ page }) => {
  await page.route('**/api/auth/status', (route) =>
    route.fulfill({ json: { ...STATUS, auth_mode: 'local', local_auth_enabled: true, email_auth: undefined } }))
  await serveLoginShell(page)
  await page.goto('/login')
  await expect(page.getByLabel('Username')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Email me a code' })).toHaveCount(0)
})
