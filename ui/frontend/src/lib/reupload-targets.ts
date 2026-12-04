import { ApiError } from './api.ts'
import { targetName } from './target-name.ts'
import type { SessionUser } from '@/types'

type Translate = (key: string, options?: Record<string, string>) => string

/** The external targets a finished recipe can be re-uploaded to, in menu order. */
const EXTERNAL_TARGETS = ['tandoor', 'mealie'] as const

/**
 * Targets the re-upload menus offer: Tandoor and Mealie only once the server says their URL and token are set
 * (`upload_targets` in /api/me). Nothing while the session is still loading; both from an older server that
 * does not send the list, as before.
 */
export function reuploadTargets(session: Pick<SessionUser, 'upload_targets'> | null | undefined): string[] {
  if (!session) return []
  const configured = session.upload_targets
  if (!Array.isArray(configured)) return [...EXTERNAL_TARGETS]
  return EXTERNAL_TARGETS.filter((target) => configured.includes(target))
}

/** Toast text for a failed re-upload: the server's stable codes in the UI language, else its message. */
export function reuploadErrorMessage(err: unknown, target: string, t: Translate): string {
  if (err instanceof ApiError && err.code === 'target_not_configured') {
    return t('tasks.reuploadNotConfigured', { target: targetName(target, t) })
  }
  return err instanceof Error && err.message ? err.message : t('tasks.reuploadFailed')
}
