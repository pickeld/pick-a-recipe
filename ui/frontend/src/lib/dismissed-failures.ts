/** Closing a failure notice on Home.

Home lists the last failed imports from the history. Closing one is saved on
the server for the account (POST /api/history/<id>/dismiss), so it stays closed
on every device and after a reload. Nothing is deleted. The keys are
`history:<id>` for a history row and `job:<id>` for a failure seen live.
*/
import type { FailureNotice } from './settings-form.ts'

/** Keys to hide when the user closes `notice`.

The same error often fails several imports, and only the first of each text is
shown. Closing it hides all of them, or the next copy would take its place.
*/
export function keysToDismiss(
  notice: FailureNotice,
  all: readonly FailureNotice[],
): string[] {
  const message = notice.message.trim()
  const keys = all.filter((item) => item.message.trim() === message).map((item) => item.key)
  return keys.includes(notice.key) ? keys : [...keys, notice.key]
}

/** The history ids among notice keys: the ones the server has to be told about. */
export function historyIdsOf(keys: readonly string[]): number[] {
  const ids: number[] = []
  for (const key of keys) {
    const match = /^history:(\d+)$/.exec(key)
    if (match) ids.push(Number(match[1]))
  }
  return ids
}
