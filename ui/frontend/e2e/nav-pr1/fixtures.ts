import type { Locator, Page, Route } from '@playwright/test'

import { expect, sent, test as base } from '../fixtures.ts'

export { expect }

type Call = { params: Record<string, string>; url: URL; body: unknown }
type Handler = (call: Call) => unknown

class Status {
  readonly status: number
  readonly json: unknown
  constructor(status: number, json: unknown) {
    this.status = status
    this.json = json
  }
}
const status = (code: number, json: unknown = {}) => new Status(code, json)

/** Method-aware API stubs over the shared ones: unmatched requests fall through to `../fixtures.ts`. */
export class MockApi {
  private readonly routes: { key: string; method: string; pattern: RegExp; keys: string[]; handle: Handler }[] = []
  private readonly calls: { key: string; body: unknown }[] = []

  /** `key` is `METHOD /path/:param`; a later registration wins. */
  on(key: string, reply: unknown): this {
    const [method, path] = key.split(' ')
    const keys: string[] = []
    const pattern = new RegExp(`^${path.replace(/:(\w+)/g, (_, name: string) => (keys.push(name), '([^/]+)'))}$`)
    this.routes.unshift({ key, method, pattern, keys, handle: typeof reply === 'function' ? (reply as Handler) : () => reply })
    return this
  }

  bodies(key: string): unknown[] {
    return this.calls.filter((c) => c.key === key).map((c) => c.body)
  }

  count(key: string): number {
    return this.bodies(key).length
  }

  async handle(route: Route): Promise<void> {
    const request = route.request()
    const url = new URL(request.url())
    for (const { key, method, pattern, keys, handle } of this.routes) {
      const match = method === request.method() ? pattern.exec(url.pathname) : null
      if (!match) continue
      const body = request.postDataJSON() as unknown
      this.calls.push({ key, body })
      const reply = handle({ params: Object.fromEntries(keys.map((k, i) => [k, match[i + 1]])), url, body })
      return reply instanceof Status ? route.fulfill({ status: reply.status, json: reply.json }) : route.fulfill({ json: reply })
    }
    return route.fallback()
  }
}

const NAMES: Record<string, string> = { r1: 'Tomato soup', r2: 'Lentil stew', r3: 'Pea risotto' }
const nameOf = (id: string) => NAMES[id] ?? `Recipe ${id}`
const STAMP = '2026-12-01 10:00:00'

const summary = (id: string) => ({
  id, slug: id, name: nameOf(id), description: '', servings: 2, total_minutes: null, image_url: null, tags: [], favorite: false,
  rating: null, last_cooked: null, cook_count: 0, calories: null, source_kind: 'manual', language: 'en', created_at: STAMP,
})
const recipe = (id: string) => ({
  ...summary(id), base_servings: 2, yield_text: '', prep_time: '', cook_time: '', total_time: '', source_url: '', cuisine: '',
  category: '', images: [], ingredients: [], steps: [], nutrition: null, collections: [], units: 'original', created_by: 'cook',
  updated_at: STAMP, user: { favorite: false, rating: null, note: '', cook_count: 0, last_cooked: null },
})
export const job = (id: string, extra: Record<string, unknown> = {}) => ({
  id, url: `https://video.example/${id}`, status: 'failed', progress: 0, current_stage: null, stage_message: null,
  video_title: `Job ${id}`, error_message: 'It broke', created_at: STAMP, updated_at: STAMP, retry_from_history_id: null,
  llm_tokens_used: 0, queue_priority: 0, user_id: 'cook', attempts: 1, next_run_at: null, lease_expires_at: null,
  state_changed_at: STAMP, ...extra,
})
const started = (id: string) => ({ job_id: id, status: 'queued', url: 'https://video.example/new', queue_position: 1, message: 'Queued' })
const page1 = (items: unknown[]) => ({ items, total: items.length, limit: 300, offset: 0 })
const history = (status: 'success' | 'failed') => ({
  id: 41, job_id: null, url: 'https://video.example/old', video_title: 'Old video', recipe_name: status === 'success' ? 'Old soup' : null,
  recipe_data: null, thumbnail_path: null, thumbnail_data: null, status, error_message: status === 'failed' ? 'It broke' : null,
  output_target: null, created_at: STAMP, can_manage: true,
})
const candidate = (id: string, have: string[]) => ({
  id, name: nameOf(id), total_minutes: null, tags: [], image_url: null, coverage: 1, have, missing: [], score: 1, favorite: false, last_cooked: null,
})

function seed(api: MockApi): void {
  api
    .on('GET /api/kitchen/recipes', page1([summary('r1')]))
    .on('GET /api/kitchen/recipes/:id', ({ params }: Call) => recipe(params.id))
    .on('POST /api/kitchen/recipes', recipe('r9'))
    .on('GET /api/kitchen/tags', { tags: [] })
    .on('GET /api/kitchen/collections', { collections: [] })
    .on('GET /api/kitchen/cook-log', { entries: [{ id: 1, recipe_id: 'r2', name: nameOf('r2'), cooked_on: '2026-11-30', servings: null, note: '' }] })
    .on('GET /api/kitchen/stats', {
      year: 2026, times_cooked: 1, distinct_recipes: 1, top: [{ recipe_id: 'r3', name: nameOf('r3'), times: 1 }],
      by_month: Array(12).fill(0), library_size: 1, added_this_year: 1,
    })
    .on('GET /api/jobs', { jobs: [job('j1', { status: 'queued', video_title: 'Queued pasta', queue_position: 1, error_message: null })] })
    .on('GET /api/jobs/:id', ({ params }: Call) => (params.id === 'missing' ? status(404, { error: 'Job not found' }) : job(params.id)))
    .on('GET /api/history', ({ url }: Call) => page1(url.searchParams.get('status') === 'success' ? [history('success')] : []))
    .on('GET /api/tasks', { tasks: [], counts: {} })
    .on('GET /api/recipes', page1([{ ...history('failed'), source_type: 'history', updated_at: STAMP, progress: null, current_stage: null, stage_message: null }]))
    .on('POST /api/jobs/retry', started('j-new'))
    .on('POST /api/jobs', started('j7'))
    .on('GET /api/kitchen/import/sources', { mealie: false, tandoor: false, admin: false })
    .on('POST /api/kitchen/import/schema', {
      token: 't1', kind: 'schema', count: 2,
      recipes: [
        { index: 0, name: 'Soup again', ingredients: 2, steps: 1, url: '', duplicate_of: 'r1' },
        { index: 1, name: 'Fresh stew', ingredients: 2, steps: 1, url: '', duplicate_of: null },
      ],
    })
    .on('POST /api/kitchen/import/url', { pipeline: true, duplicate_of: null })
    .on('POST /api/kitchen/import/commit', { imported: 1, ids: ['r5'], skipped: 0, failed: [] })
    .on('GET /api/kitchen/souschef/diets', { diets: [] })
    .on('POST /api/kitchen/souschef/suggest', {
      candidates: [candidate('r1', ['tomato']), candidate('r3', ['peas'])],
      picks: [{ recipe: candidate('r1', ['tomato']), why: 'Uses your tomatoes', substitutions: [] }],
      reply: 'Try this', ai: true,
    })
    .on('POST /api/kitchen/souschef/invent', { draft: { name: 'Invented omelette', recipeIngredient: ['2 eggs'], recipeInstructions: ['Whisk and cook'] } })
    .on('POST /api/kitchen/souschef/save-draft', { id: 'r8' })
}

export const test = base.extend<{ api: MockApi }>({
  api: [
    async ({ context }, provide) => {
      const api = new MockApi()
      seed(api)
      await context.route(/\/api\//, (route) => api.handle(route))
      await provide(api)
    },
    { auto: true },
  ],
})

const withoutMetadata = (data: Record<string, unknown>) => Object.fromEntries(Object.entries(data).filter(([key]) => key !== 'metadata'))

export const visits = async (page: Page) => (await sent(page, 'app', 'visitProposed')).map((m) => withoutMetadata(m.data))
export const lastOverlayState = async (page: Page) => (await sent(page, 'app', 'overlayState')).map((m) => withoutMetadata(m.data)).at(-1)

/** Opens a path in app mode and waits until its screen reported itself rendered. */
export async function open(page: Page, path: string): Promise<void> {
  await page.goto(path)
  await expect.poll(async () => (await sent(page, 'app', 'visitRendered')).some((m) => m.data.path === path)).toBe(true)
}

/** One action must add exactly one advance proposal for `path` and leave the WebView where it was. */
export async function expectProposal(page: Page, path: string, act: () => Promise<unknown>): Promise<void> {
  const url = page.url()
  const before = (await visits(page)).length
  await act()
  await expect.poll(async () => (await visits(page)).slice(before)).toEqual([{ path, action: 'advance' }])
  expect(page.url()).toBe(url)
}

/** The capture-phase interceptor would also propose a plain router Link, so check it really is an AppLink. */
export async function expectLinkProposal(page: Page, link: Locator, path: string): Promise<void> {
  await expect(link).toHaveAttribute('data-app-link', '')
  await expectProposal(page, path, () => link.click())
}

/**
 * Sonner stacks toasts and the front one covers the rest until the stack is hovered open. Every toast must
 * be mounted before the hover: a later one shifts the stack and collapses it again.
 */
export async function openToastAction(page: Page, text: string, action: string, count = 2): Promise<void> {
  const toast = page.locator('[data-sonner-toast]', { hasText: text })
  await expect(page.locator('[data-sonner-toast][data-mounted="true"]')).toHaveCount(count)
  await expect(async () => {
    await page.locator('[data-sonner-toast][data-front="true"]').hover()
    await expect(toast).toHaveAttribute('data-expanded', 'true', { timeout: 1000 })
  }).toPass()
  await toast.getByRole('button', { name: action, exact: true }).click()
}
