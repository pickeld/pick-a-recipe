import { ApiError } from './api.ts'

/** Longest Retry-After waited out before the one automatic retry; a longer one is shown to the user instead. */
export const MAX_AUTO_RETRY_SECONDS = 15

/** The server is busy with this user's other AI request, or still running the first try of this save. */
export function isSaveBusy(err: unknown): boolean {
  return err instanceof ApiError && (err.status === 429 || (err.status === 409 && err.code === 'busy'))
}

/**
 * Send a Sous Chef save. When the server answers busy, wait its Retry-After and send once more with the same
 * key (the server replays the first save, so a retry never stores a recipe twice). A second busy answer, or
 * a wait over MAX_AUTO_RETRY_SECONDS, is thrown for the caller to show.
 */
export async function saveWithRetry<T>(
  send: () => Promise<T>,
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
): Promise<T> {
  try {
    return await send()
  } catch (err) {
    if (!isSaveBusy(err)) throw err
    const wait = (err as ApiError).retryAfter ?? 5
    if (wait > MAX_AUTO_RETRY_SECONDS) throw err
    await sleep(wait * 1000)
    return send()
  }
}
