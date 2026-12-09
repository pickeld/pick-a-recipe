import { expect, test } from '../fixtures.ts'
import { SWAP, stubRecipeChat } from './shared.ts'

const open = (page: import('@playwright/test').Page) => page.getByRole('button', { name: 'Ask Sous Chef' }).click()

test('on a recipe the chat is about it, and a swap is applied with Undo', async ({ page }) => {
  const seen = await stubRecipeChat(page, () => ({ json: { reply: 'Olive oil works. <b>x</b>', proposals: [SWAP] } }))
  await page.goto('/library/a')
  await open(page)
  await expect(page.getByTestId('souschef-about')).toHaveText('About: Recipe A')
  for (const name of ['Replace an ingredient', 'Make it vegetarian', 'What goes with it?', 'Can I make it ahead?']) {
    await expect(page.getByRole('button', { name })).toBeVisible()
  }
  await page.getByRole('button', { name: 'Replace an ingredient' }).click()
  await expect(page.getByTestId('souschef-reply')).toHaveText('Olive oil works. <b>x</b>')
  expect(seen.chat[0].postDataJSON()).toEqual({ message: 'Replace an ingredient', history: [], lang: 'en' })
  expect(seen.chat[0].url()).not.toContain('servings=')
  const card = page.getByTestId('souschef-proposal')
  await expect(card).toContainText('50 g butter, melted')
  await expect(card).toContainText('3 tbsp olive oil')
  await expect(card).toContainText('Dairy free')

  await card.getByRole('button', { name: 'Apply' }).click()
  await expect(card.getByRole('button', { name: 'Applied' })).toBeDisabled()
  expect(seen.patches).toHaveLength(1)
  expect(seen.patches[0]).toEqual({ ingredients: [
    { raw: '200 g flour', section: '', food: 'flour', quantity: '200', unit: 'g', notes: '', optional: false, scalable: true },
    { raw: '', section: '', food: 'olive oil', quantity: '3', unit: 'tbsp', notes: '', optional: false },
  ] })

  await page.getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(card.getByRole('button', { name: 'Apply' })).toBeEnabled()
  expect(seen.patches).toHaveLength(2)
  expect(seen.patches[1]).toEqual({ ingredients: [
    { raw: '200 g flour', section: '', food: 'flour', quantity: '200', unit: 'g', notes: '', optional: false, scalable: true },
    { raw: '50 g butter, melted', section: '', food: 'butter', quantity: '50', unit: 'g', notes: 'melted', optional: false, scalable: true },
  ] })
})

test('switching to the library and back, and the conversation stays per recipe', async ({ page }) => {
  await stubRecipeChat(page, () => ({ json: { reply: 'Sure.', proposals: [] } }))
  await page.goto('/library/a')
  await open(page)
  await page.getByRole('textbox', { name: 'Ask about this recipe…' }).fill('Can I freeze it?')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByTestId('souschef-reply')).toHaveText('Sure.')

  await page.getByRole('button', { name: 'Back to the library' }).click()
  await expect(page.getByTestId('souschef-about')).toBeHidden()
  await expect(page.getByRole('button', { name: 'Find recipes' }).first()).toBeVisible()
  await page.getByRole('button', { name: 'Ask about this recipe' }).click()
  await expect(page.getByTestId('souschef-reply')).toHaveText('Sure.')
})

test('off a recipe page the bubble is the library helper', async ({ page }) => {
  await stubRecipeChat(page, () => ({ json: { reply: 'x', proposals: [] } }))
  await page.goto('/library')
  await open(page)
  await expect(page.getByTestId('souschef-about')).toBeHidden()
  await expect(page.getByRole('button', { name: 'Find recipes' }).first()).toBeVisible()
})

test('a server without an AI provider says so', async ({ page }) => {
  await stubRecipeChat(page, () => ({ status: 503, json: { error: 'No AI provider is configured.' } }))
  await page.goto('/library/a')
  await open(page)
  await page.getByRole('button', { name: 'Make it vegetarian' }).click()
  await expect(page.getByText('Sous Chef needs an AI provider. An admin can set one up in Settings.')).toBeVisible()
})

test('Hebrew asks for a Hebrew reply', async ({ page }) => {
  const seen = await stubRecipeChat(page, () => ({ json: { reply: 'כן.', proposals: [] } }))
  await page.goto('/library/a?lang=he')
  await page.getByRole('button', { name: 'שאלו את הסו שף' }).click()
  await page.getByRole('button', { name: 'להפוך לצמחוני' }).click()
  await expect(page.getByTestId('souschef-reply')).toHaveText('כן.')
  expect(seen.chat[0].postDataJSON()).toMatchObject({ lang: 'he', message: 'להפוך לצמחוני' })
})
