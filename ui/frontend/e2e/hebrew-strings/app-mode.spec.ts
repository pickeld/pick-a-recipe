import AxeBuilder from '@axe-core/playwright'

import { open } from '../fixtures.ts'
import { expect, test } from '../nav-pr1/fixtures.ts'

const ADMIN = { user: 'cook', is_admin: true, auth_mode: 'local', local_auth_enabled: true }
const PROVIDER = { id: 'openai', name: 'OpenAI', api_type: 'openai', api_key: 'sk-x', base_url: '', model: 'gpt-4o' }
const MODELS = [
  { id: 'gpt-4o', name: 'GPT-4o', input_cost: 2.5, output_cost: 10, context: 128000, unit: 'token' },
  { id: 'gpt-4o-mini', name: 'GPT-4o mini', input_cost: 0.15, output_cost: 0.6, context: 128000, unit: 'token' },
]

test.use({ locale: 'he-IL' })

test.beforeEach(async ({ api }) => {
  api
    .on('GET /api/me', ADMIN)
    .on('GET /api/config', { ai_providers: JSON.stringify([PROVIDER]), library_enabled: 'true' })
    .on('GET /api/ai/providers', { providers: [PROVIDER], api_types: { openai: { catalog: 'openai' } }, compatible_catalogs: {}, model_warning: null })
    .on('GET /api/ai/model-catalog', { models: MODELS })
    .on('GET /api/auth/status', { auth_mode: 'local', local_auth_enabled: true, mobile_auth_enabled: false })
    .on('GET /api/users', { users: [{ username: 'cook', is_admin: true, has_password: true, is_oidc: false, email: '' }], admin_count: 1 })
})

test('the AI cards read in Hebrew and every provider field has a label', async ({ page }) => {
  await open(page, '/settings')
  await expect(page.getByText('ספקי בינה מלאכותית', { exact: true })).toBeVisible()
  await expect(page.getByText('משימות בינה מלאכותית', { exact: true })).toBeVisible()
  await expect(page.getByLabel('שם', { exact: true })).toHaveValue('OpenAI')
  await expect(page.getByLabel('מפתח API', { exact: true })).toHaveValue('sk-x')
  await expect(page.getByLabel('מודל ברירת מחדל')).toHaveValue('gpt-4o')
  await expect(page.getByRole('combobox', { name: 'ספק', exact: true }).first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'עיון בשני מודלים' }).first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'הוספת ספק' })).toBeVisible()
  await expect(page.getByText('gpt-4o: קלט $2.50 · פלט $10 למיליון טוקנים · הקשר של 128K.').first()).toBeVisible()
  for (const english of ['AI Providers', 'AI Tasks', 'API key', 'Remove', 'Add provider']) {
    await expect(page.getByText(english, { exact: true })).toHaveCount(0)
  }
  await page.getByRole('button', { name: 'עיון בשני מודלים' }).first().click()
  await expect(page.getByRole('searchbox', { name: 'חיפוש מודלים' })).toBeVisible()
  await expect(page.getByRole('combobox', { name: 'מיון המודלים' })).toBeVisible()

  await page.waitForLoadState('networkidle')
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished.catch(() => undefined))))
  // Only the two AI cards: the rest of the settings page is another change.
  await page.evaluate(() => {
    for (const card of document.querySelectorAll('[data-slot="card"]')) {
      const title = card.querySelector('[data-slot="card-title"]')?.textContent ?? ''
      if (title.includes('ספקי בינה מלאכותית') || title.includes('משימות בינה מלאכותית')) card.setAttribute('data-axe-scope', '')
    }
  })
  expect(await page.locator('[data-axe-scope]').count()).toBe(2)
  const { violations } = await new AxeBuilder({ page })
    .include('[data-axe-scope]')
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'])
    .analyze()
  expect(violations.map((v) => ({ rule: v.id, targets: v.nodes.map((n) => n.target.join(' ')) }))).toEqual([])
})

test('the rest of settings reads in Hebrew and the whole page has named fields', async ({ page }) => {
  await open(page, '/settings')
  await expect(page.getByText('הגדירו את אפליקציית Pick-a-Recipe')).toBeVisible()
  await expect(page.getByLabel('מספר מרבי של משימות במקביל')).toHaveValue('3')
  await expect(page.getByRole('link', { name: 'מאגר מזון פתוח' })).toBeVisible()
  for (const english of ['Configure your Pick-a-Recipe application', 'Backup Settings', 'Nutrition lookup', 'Your account', 'Accounts']) {
    await expect(page.getByText(english, { exact: true })).toHaveCount(0)
  }

  await page.waitForLoadState('networkidle')
  await page.evaluate(() => Promise.all(document.getAnimations().map((a) => a.finished.catch(() => undefined))))
  // The switched-off Mealie and Tandoor cards are drawn at 60% opacity, which fails contrast: a design call left
  // out of this check, not a label or language issue.
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).disableRules(['color-contrast']).analyze()
  expect(violations.map((v) => ({ rule: v.id, targets: v.nodes.map((n) => n.target.join(' ')) }))).toEqual([])
})
