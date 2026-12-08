import type { Page } from '@playwright/test'

import { RECIPE } from '../nav-pr2/fixtures.ts'

const ME = { user: 'cook', is_admin: false, auth_mode: 'local', local_auth_enabled: true }

/** The server's side of the units setting: /api/me carries the account default, the recipe says which units it was asked for. */
export async function stubUnits(page: Page, state: { account: string; patches: unknown[]; failPatch?: boolean }) {
  await page.route(/\/api\/me$/, (route) => {
    if (route.request().method() === 'PATCH') {
      state.patches.push(route.request().postDataJSON())
      if (state.failPatch) return route.fulfill({ status: 500, json: { error: 'boom' } })
      state.account = (route.request().postDataJSON() as { recipe_units: string }).recipe_units
      return route.fulfill({ json: { recipe_units: state.account } })
    }
    return route.fulfill({ json: { ...ME, recipe_units: state.account } })
  })
  await page.route(/\/api\/kitchen\/recipes\/r1(\?.*)?$/, (route) => {
    const units = new URL(route.request().url()).searchParams.get('units') ?? 'original'
    return route.fulfill({ json: { ...RECIPE, units, steps: [{ ...RECIPE.steps[0], text: `Units: ${units}` }] } })
  })
}
