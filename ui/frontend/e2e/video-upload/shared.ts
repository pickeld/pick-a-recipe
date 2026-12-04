import type { Page, Request, Route } from '@playwright/test'

export const UPLOAD = /\/api\/jobs\/upload$/
export const started = (id: string) => ({ job_id: id, status: 'queued', url: 'upload:0123', queue_position: 1, message: 'Job queued' })

/** Records upload requests; each one waits for the test to answer it. */
export class Uploads {
  readonly requests: Request[] = []
  private readonly waiting: Route[] = []

  async install(page: Page): Promise<void> {
    await page.route(UPLOAD, (route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      this.requests.push(route.request())
      this.waiting.push(route)
    })
  }

  keys(): (string | null)[] {
    return this.requests.map((r) => r.headers()['idempotency-key'] ?? null)
  }

  /** Answers the oldest unanswered request once it has arrived. */
  async answer(page: Page, status: number, json: unknown, headers: Record<string, string> = {}): Promise<void> {
    while (!this.waiting.length) await page.waitForTimeout(20)
    const route = this.waiting.shift()!
    if (typeof json === 'string') await route.fulfill({ status, body: json, headers: { 'content-type': 'text/html', ...headers } })
    else await route.fulfill({ status, json, headers })
  }
}

export async function pickVideo(page: Page, name = 'IMG_1234.MOV', bytes = 64 * 1024): Promise<void> {
  await page.getByRole('tab', { name: 'Video' }).click()
  await page.getByLabel('Video file').setInputFiles({ name, mimeType: 'video/quicktime', buffer: Buffer.alloc(bytes, 1) })
}
