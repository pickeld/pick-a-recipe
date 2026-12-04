import { expectLinkProposal, open, test } from '../fixtures.ts'
import { stubEvents } from './shared.ts'

test('the planner and the list propose the event screens to the app', async ({ page }) => {
  await stubEvents(page)
  await open(page, '/planner')
  await expectLinkProposal(page, page.getByRole('main').getByRole('link', { name: 'Event menus' }), '/events')
  await open(page, '/events')
  await expectLinkProposal(page, page.getByRole('main').getByRole('link', { name: /Pesach seder/ }), '/events/1')
})
