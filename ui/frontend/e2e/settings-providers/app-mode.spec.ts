import { expect, test } from '../nav-pr1/fixtures.ts'

const ADMIN = { user: 'cook', is_admin: true, auth_mode: 'local', local_auth_enabled: true }
const PROVIDER = { id: 'gemini', name: 'Google Gemini', api_type: 'gemini', api_key: 'x', base_url: '', model: '' }
const API_TYPES = {
  gemini: { catalog: 'google', example_model: 'gemini-3.6-flash' },
  anthropic: { catalog: 'anthropic', example_model: 'claude-sonnet-4-5' },
}

test('the default model example follows the provider kind, on a fresh field', async ({ page, api }) => {
  api
    .on('GET /api/me', ADMIN)
    .on('GET /api/config', { ai_providers: JSON.stringify([PROVIDER]), library_enabled: 'true' })
    .on('GET /api/ai/providers', { providers: [PROVIDER], api_types: API_TYPES, compatible_catalogs: {}, model_warning: null })
    .on('GET /api/ai/model-catalog', { models: [] })
  await page.goto('/settings')
  const model = page.getByLabel('Default model')
  await expect(model).toHaveAttribute('placeholder', 'gemini-3.6-flash')
  await model.evaluate((el) => el.setAttribute('data-old', ''))
  await page.getByRole('combobox', { name: 'Provider', exact: true }).first().click()
  await page.getByRole('option', { name: 'Anthropic (Claude)' }).click()
  await expect(model).toHaveAttribute('placeholder', 'claude-sonnet-4-5')
  await expect(model).not.toHaveAttribute('data-old')
})
