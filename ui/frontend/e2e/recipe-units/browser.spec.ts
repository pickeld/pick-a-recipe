import type { Page } from '@playwright/test'

import { DETAIL } from '../nav-pr2/fixtures.ts'
import { expect, test } from '../fixtures.ts'
import { stubUnits } from './shared.ts'

const radio = (page: Page, name: string) => page.getByRole('radio', { name, exact: true })

test('account default reaches recipe and cook mode without changing on toggle', async ({ page }) => {
  const state = { account: 'metric', patches: [] as unknown[] }
  await stubUnits(page, state)
  await page.goto(DETAIL)
  await expect(page.getByText('Units: metric')).toBeVisible()
  await expect(radio(page, 'Metric')).toBeChecked()

  await page.goto(`${DETAIL}/cook`)
  await expect(page.getByText('Units: metric').first()).toBeVisible()

  // A toggle is this device's choice only, and an explicit Original beats the account default.
  await page.goto(DETAIL)
  await radio(page, 'Original').click()
  await expect(page.getByText('Units: original')).toBeVisible()
  await page.goto(`${DETAIL}/cook`)
  await expect(page.getByText('Units: original').first()).toBeVisible()
  expect(state.patches).toEqual([])
})

test('failed save preserves the previous choice', async ({ page }) => {
  const state = { account: 'metric', patches: [] as unknown[], failPatch: true }
  await stubUnits(page, state)
  await page.goto('/settings')
  await expect(radio(page, 'Metric')).toBeChecked()
  await radio(page, 'US').click()
  await expect(page.getByText('Could not save your units')).toBeVisible()
  await expect(radio(page, 'Metric')).toBeChecked()

  // Saved, the account default changes and a leftover device choice no longer hides it.
  state.failPatch = false
  await page.goto(DETAIL)
  await radio(page, 'Original').click()
  await page.goto('/settings')
  await radio(page, 'US').click()
  await expect(radio(page, 'US')).toBeChecked()
  await page.goto(DETAIL)
  await expect(page.getByText('Units: us')).toBeVisible()
  expect(state.patches).toEqual([{ recipe_units: 'us' }, { recipe_units: 'us' }])
})

test('tapping the current account default clears a leftover device choice', async ({ page }) => {
  const state = { account: 'metric', patches: [] as unknown[] }
  await stubUnits(page, state)
  await page.goto(DETAIL)
  await radio(page, 'US').click()
  await expect(page.getByText('Units: us')).toBeVisible()
  await page.goto('/settings')
  await expect(radio(page, 'Metric')).toBeChecked() // the session has arrived
  await radio(page, 'Metric').click()
  await page.goto(DETAIL)
  await expect(page.getByText('Units: metric')).toBeVisible()
  expect(state.patches).toEqual([])
})
