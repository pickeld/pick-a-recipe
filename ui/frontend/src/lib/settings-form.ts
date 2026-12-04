/** Merge a settings draft with the values currently in the inputs.

Password managers fill secret fields without telling React, so the draft can
miss a key the user can see. The live value is what gets saved. A live value
equal to what is already stored is left out, so an untouched field cannot
wipe a saved key.
*/
export function mergeLiveValues(
  draft: Record<string, string>,
  live: Record<string, string | undefined>,
  saved: Record<string, string>,
): Record<string, string> {
  const patch: Record<string, string> = { ...draft }
  for (const [key, value] of Object.entries(live)) {
    if (value === undefined) continue
    if (value !== (saved[key] ?? '')) patch[key] = value
  }
  return patch
}

export interface FailureNotice {
  key: string
  message: string
}

/** Notices still worth showing: drop blanks, dismissals, and repeated text. */
export function visibleFailureNotices(
  live: readonly FailureNotice[],
  history: readonly FailureNotice[],
  dismissed: readonly string[],
): FailureNotice[] {
  const dismissedSet = new Set(dismissed)
  const seen = new Set<string>()
  const out: FailureNotice[] = []
  for (const notice of [...live, ...history]) {
    const message = notice.message.trim()
    if (!message || dismissedSet.has(notice.key) || seen.has(message)) continue
    seen.add(message)
    out.push({ key: notice.key, message })
  }
  return out
}

export interface ProviderRow {
  id: string
  name: string
  model: string
}

/** A named provider with no model would fail every import, so it cannot be saved.
An entirely empty row is a template the server drops, so it passes. */
export function needsModel(row: ProviderRow): boolean {
  return row.name.trim() !== '' && row.model.trim() === ''
}

/** The server's warning that the extraction provider has no model. */
export interface ModelWarning {
  provider_id: string
  provider: string
  /** Set when ai_extraction_model overrides the provider's model: imports use it. */
  override_model?: string | null
  fallback_model: string | null
  fallback_key: string | null
}

/** The warning to show, or null once the form already gives that provider a model. */
export function pendingModelWarning(
  warning: ModelWarning | null | undefined,
  rows: readonly ProviderRow[] | null,
): ModelWarning | null {
  if (!warning) return null
  const row = rows?.find(r => r.id === warning.provider_id)
  return row && row.model.trim() ? null : warning
}

/** The locale key and values that describe a warning: which model imports use, if any. */
export function modelWarningMessage(warning: ModelWarning): {
  key: 'aiProviders.modelWarningOverride' | 'aiProviders.modelWarningFallback' | 'aiProviders.modelWarningNone'
  params: { provider: string; model?: string }
} {
  const provider = warning.provider
  if (warning.override_model) {
    return { key: 'aiProviders.modelWarningOverride', params: { provider, model: warning.override_model } }
  }
  if (warning.fallback_model) {
    return { key: 'aiProviders.modelWarningFallback', params: { provider, model: warning.fallback_model } }
  }
  return { key: 'aiProviders.modelWarningNone', params: { provider } }
}
