import { expect, open, test } from '../fixtures.ts'
import { SWAP, stubRecipeChat } from './shared.ts'

test('in the Android app the bubble on a recipe page is recipe mode, with a plain request on the cookie session', async ({ page }) => {
  const seen = await stubRecipeChat(page, () => ({ json: { reply: 'Olive oil works.', proposals: [SWAP] } }))
  await open(page, '/library/a')
  await page.getByRole('button', { name: 'Ask Sous Chef' }).tap()
  await expect(page.getByTestId('souschef-about')).toHaveText('About: Recipe A')
  await page.getByRole('button', { name: 'Replace an ingredient' }).tap()
  await expect(page.getByTestId('souschef-reply')).toHaveText('Olive oil works.')
  expect(seen.chat[0].method()).toBe('POST')
  await page.getByTestId('souschef-proposal').getByRole('button', { name: 'Apply' }).tap()
  await expect(page.getByRole('button', { name: 'Applied' })).toBeDisabled()
  expect(seen.swaps).toHaveLength(1)
  expect(seen.swaps[0].url).toBe('/api/kitchen/recipes/a/ingredients/2/swap')
  await expect(page).toHaveURL(/\/library\/a$/)
})
