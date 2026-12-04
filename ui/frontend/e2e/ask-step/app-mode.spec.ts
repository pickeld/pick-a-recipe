import { expect, open, test } from '../fixtures.ts'
import { stubAsk } from './shared.ts'

test('asks from the Android app with a plain request on the cookie session', async ({ page }) => {
  const asked = await stubAsk(page, () => ({ json: { answer: 'Yes, about 3/4 as much oil.' } }))
  await open(page, '/library/a/cook')
  await expect(page.getByText('Melt the butter.')).toBeVisible()
  await page.getByRole('button', { name: 'Ask about this step' }).tap()
  const field = page.getByRole('textbox', { name: 'Your question about this step' })
  await expect(field).toBeFocused()
  await field.fill('Oil instead of butter?')
  await field.press('Enter')
  await expect(page.getByTestId('ask-step-answer')).toHaveText('Yes, about 3/4 as much oil.')
  await expect(field).not.toBeFocused()
  expect(asked).toHaveLength(1)
  expect(asked[0].method()).toBe('POST')
  expect(asked[0].postDataJSON()).toEqual({ step: 0, question: 'Oil instead of butter?', lang: 'en' })
  await expect(page).toHaveURL(/\/library\/a\/cook$/)
})
