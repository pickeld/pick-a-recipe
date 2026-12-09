import { expect, test } from '../fixtures.ts'
import { SWAP, SWAP_B, stubRecipeChat } from './shared.ts'

const open = (page: import('@playwright/test').Page) => page.getByRole('button', { name: 'Ask Sous Chef' }).click()

test('on a recipe the chat is about it, and a swap is applied with Undo', async ({ page }) => {
  const seen = await stubRecipeChat(page, () => ({ json: { reply: 'Olive oil works. <b>x</b>', proposals: [SWAP] } }))
  await page.goto('/library/a')
  await open(page)
  await expect(page.getByTestId('souschef-about')).toHaveText('About: Recipe A')
  await expect(page.getByTestId('souschef-log')).toHaveAttribute('aria-live', 'polite')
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
  await expect(card).toContainText("Steps that mention the old ingredient aren't rewritten, and nutrition you entered by hand isn't changed.")
  await expect(page.getByTestId('souschef-basis')).toBeHidden()

  await card.getByRole('button', { name: 'Apply: replace butter with olive oil' }).click()
  await expect(card.getByRole('button', { name: 'Applied' })).toBeDisabled()
  expect(seen.swaps).toHaveLength(1)
  expect(seen.swaps[0].url).toBe('/api/kitchen/recipes/a/ingredients/2/swap')
  expect(seen.swaps[0].body).toEqual({
    expected: { food: 'butter', quantity: '50', unit: 'g', notes: 'melted', section: '', raw: '50 g butter, melted', optional: false, scalable: true },
    replacement: { food: 'olive oil', quantity: '3', unit: 'tbsp', notes: '', section: '' },
  })

  await page.getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(card.getByRole('button', { name: 'Apply: replace butter with olive oil' })).toBeEnabled()
  expect(seen.swaps).toHaveLength(1)
  expect(seen.undos).toEqual([{ url: '/api/kitchen/recipes/a/ingredients/2/swap/undo', body: { token: 'tok-1' } }])
})

test('an Undo after the recipe changed says so and leaves the swap in place', async ({ page }) => {
  const seen = await stubRecipeChat(page, () => ({ json: { reply: 'Olive oil works.', proposals: [SWAP] } }))
  await page.goto('/library/a')
  await open(page)
  await page.getByRole('button', { name: 'Replace an ingredient' }).click()
  await page.getByTestId('souschef-proposal').getByRole('button', { name: 'Apply' }).click()
  await expect(page.getByRole('button', { name: 'Applied' })).toBeDisabled()
  seen.revisions.a += 1
  await page.getByRole('button', { name: 'Undo', exact: true }).click()
  await expect(page.getByText("Can't undo: the recipe changed after the swap.")).toBeVisible()
  await expect(page.getByRole('button', { name: 'Applied' })).toBeDisabled()
  expect(seen.undos).toHaveLength(1)
})

test('identical rows in different sections are told apart', async ({ page }) => {
  const inSection = (section: string, id: number) => ({
    ...SWAP, ingredient_id: id, source: { ...SWAP.source, section }, replacement: { ...SWAP.replacement, section },
  })
  await stubRecipeChat(page, () => ({ json: { reply: 'Both can be oil.', proposals: [inSection('Crust', 2), inSection('Filling', 3)] } }))
  await page.goto('/library/a')
  await open(page)
  await page.getByRole('button', { name: 'Replace an ingredient' }).click()
  await expect(page.getByTestId('souschef-proposal-section')).toHaveText(['Section: Crust', 'Section: Filling'])
  await expect(page.getByRole('button', { name: 'Apply: replace butter (Crust) with olive oil' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Apply: replace butter (Filling) with olive oil' })).toBeVisible()
})

test('a recipe opened by its slug is written to by its id', async ({ page }) => {
  const seen = await stubRecipeChat(page, () => ({ json: { reply: 'Olive oil works.', proposals: [SWAP] } }))
  await page.goto('/library/pancakes')
  await open(page)
  await page.getByRole('button', { name: 'Replace an ingredient' }).click()
  await page.getByTestId('souschef-proposal').getByRole('button', { name: 'Apply' }).click()
  await expect(page.getByRole('button', { name: 'Applied' })).toBeDisabled()
  expect(new URL(seen.chat[0].url()).pathname).toBe('/api/kitchen/recipes/a/ai/chat')
  expect(seen.swaps[0].url).toBe('/api/kitchen/recipes/a/ingredients/2/swap')
})

test('an Apply is one request, and its button is disabled while it runs', async ({ page }) => {
  const seen = await stubRecipeChat(page, () => ({ json: { reply: 'Olive oil works.', proposals: [SWAP] } }))
  let release: () => void = () => {}
  seen.gate = new Promise<void>((resolve) => { release = resolve })
  await page.goto('/library/a')
  await open(page)
  await page.getByRole('button', { name: 'Replace an ingredient' }).click()
  const apply = page.getByTestId('souschef-proposal').getByRole('button', { name: 'Apply' })
  await apply.click()
  await expect(page.getByRole('button', { name: 'Applying…' })).toBeDisabled()
  await page.getByRole('button', { name: 'Applying…' }).click({ force: true })
  release()
  await expect(page.getByRole('button', { name: 'Applied' })).toBeDisabled()
  expect(seen.swaps).toHaveLength(1)
})

test('an ingredient that changed since the card is a conflict, not an overwrite', async ({ page }) => {
  const seen = await stubRecipeChat(page, () => ({ json: { reply: 'Olive oil works.', proposals: [SWAP] } }))
  await page.goto('/library/a')
  await open(page)
  await page.getByRole('button', { name: 'Replace an ingredient' }).click()
  seen.conflictNext = true
  await page.getByTestId('souschef-proposal').getByRole('button', { name: 'Apply' }).click()
  await expect(page.getByText('That ingredient changed since this suggestion, so nothing was changed. Ask again.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Out of date' })).toBeDisabled()
  expect(seen.swaps).toHaveLength(1)
})

test('a second recipe has its own conversation and draft', async ({ page }) => {
  const seen = await stubRecipeChat(page, (_body, id) => ({ json: { reply: `Reply about ${id}.`, proposals: id === 'a' ? [SWAP] : [SWAP_B] } }))
  const goTo = (path: string) => page.evaluate((to) => {
    window.history.pushState({}, '', to)
    window.dispatchEvent(new PopStateEvent('popstate'))
  }, path)
  await page.goto('/library/a')
  await open(page)
  await page.getByRole('button', { name: 'Replace an ingredient' }).click()
  await expect(page.getByTestId('souschef-reply')).toHaveText('Reply about a.')
  const box = page.getByRole('textbox', { name: 'Ask about this recipe…' })
  await box.fill('draft for a')

  await goTo('/library/b')
  await expect(page.getByTestId('souschef-about')).toHaveText('About: Recipe B')
  await expect(page.getByTestId('souschef-reply')).toHaveCount(0)
  await expect(box).toHaveValue('')
  await box.fill('Is sugar needed?')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByTestId('souschef-reply')).toHaveText('Reply about b.')
  expect(seen.chat[1].postDataJSON()).toEqual({ message: 'Is sugar needed?', history: [], lang: 'en' })
  expect(new URL(seen.chat[1].url()).pathname).toBe('/api/kitchen/recipes/b/ai/chat')
  await box.fill('draft for b')
  await page.getByTestId('souschef-proposal').getByRole('button', { name: 'Apply' }).click()
  await expect(page.getByRole('button', { name: 'Applied' })).toBeDisabled()
  expect(seen.swaps[0].url).toBe('/api/kitchen/recipes/b/ingredients/12/swap')

  await goTo('/library/a')
  await expect(page.getByTestId('souschef-about')).toHaveText('About: Recipe A')
  await expect(page.getByTestId('souschef-reply')).toHaveText('Reply about a.')
  await expect(box).toHaveValue('draft for a')
  await goTo('/library/b')
  await expect(box).toHaveValue('draft for b')
})

test('amounts shown scaled or converted are labelled as written in the recipe', async ({ page }) => {
  await stubRecipeChat(page, () => ({ json: { reply: 'Olive oil works.', proposals: [SWAP] } }))
  await page.goto('/library/a')
  await page.getByRole('radio', { name: 'Metric', exact: true }).click()
  await open(page)
  await page.getByRole('button', { name: 'Replace an ingredient' }).click()
  await expect(page.getByTestId('souschef-basis')).toHaveText('Amounts as written in the recipe (4 servings)')
  await page.getByRole('radio', { name: 'Original', exact: true }).click()
  await expect(page.getByTestId('souschef-basis')).toBeHidden()
})

test('the rate limit and a failing provider each get their own message', async ({ page }) => {
  let next: { status: number; json: unknown } = { status: 429, json: { error: 'Slow down' } }
  await stubRecipeChat(page, () => next)
  await page.goto('/library/a')
  await open(page)
  await page.getByRole('button', { name: 'Make it vegetarian' }).click()
  await expect(page.getByText('Too many questions for now. Try again in a little while.')).toBeVisible()
  next = { status: 503, json: { error: 'The AI provider did not answer: Timeout', code: 'ai_failed' } }
  await page.getByRole('textbox', { name: 'Ask about this recipe…' }).fill('again')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText('Sous Chef could not answer just now. Try again in a moment.')).toBeVisible()
  await expect(page.getByText('Sous Chef needs an AI provider.')).toHaveCount(0)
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
  await stubRecipeChat(page, () => ({ status: 503, json: { error: 'No AI provider is configured.', code: 'ai_not_configured' } }))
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
