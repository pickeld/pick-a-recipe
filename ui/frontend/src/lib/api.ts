/**
 * Typed fetch wrapper for the Pick-a-Recipe REST API.
 *
 * Session-cookie auth (Flask session). A 401 anywhere means "not logged in".
 * In a browser we redirect to /login, which is served by Flask and starts
 * OIDC. In the native app, sign-in is a native screen, so we tell the app
 * with the bridge `auth.expired` event instead and stay on the page.
 */

import { isNativeApp } from './native/app-mode.ts'
import { post } from './native/bridge.ts'

export class ApiError extends Error {
  status: number
  /** The server's machine-readable `code`, when it sent one. */
  code?: string
  /** Seconds from the response's Retry-After header, when it was a plain number. */
  retryAfter?: number

  constructor(status: number, message: string, code?: string, retryAfter?: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.retryAfter = retryAfter
  }
}

// Once per signed-in stretch: the requests that fail together when a session
// ends tell the app once, not once each. Any successful response re-arms it,
// so a later expiry in the same document is reported again.
let authExpiredPosted: boolean | undefined

function tellAppAuthExpired(): boolean {
  authExpiredPosted ??= post('app', 'auth.expired', {})
  return authExpiredPosted
}

/**
 * Session expired / not logged in → the native sign-in screen or the
 * server-rendered login takes over. /login is the fallback when the app's
 * bridge cannot be reached. For requests made outside request() (an upload).
 */
export function signInAgain(): void {
  if (!isNativeApp() || !tellAppAuthExpired()) window.location.href = '/login'
}

export async function request<T>(
  path: string,
  init?: RequestInit & { json?: unknown; handle401?: boolean },
): Promise<T> {
  const { json, handle401, ...rest } = init ?? {}
  const res = await fetch(path, {
    credentials: 'same-origin',
    ...rest,
    headers: {
      ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}),
      ...rest.headers,
    },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  })

  // handle401 opts out of the redirect and the native event. The sign-in call
  // needs to: a 401 there means the password was wrong, and bouncing to /login
  // would reload the page and discard the message explaining why.
  if (res.status === 401 && !handle401) {
    signInAgain()
    throw new ApiError(401, 'Not authenticated')
  }

  if (res.ok) authExpiredPosted = undefined

  const data = await res.json().catch(() => null)

  if (!res.ok) {
    const message =
      (data && typeof data === 'object' && 'error' in data
        ? String((data as { error: unknown }).error)
        : null) ?? `Request failed (${res.status})`
    const code =
      data && typeof data === 'object' && 'code' in data
        ? String((data as { code: unknown }).code)
        : undefined
    const wait = Number(res.headers.get('Retry-After'))
    throw new ApiError(res.status, message, code, Number.isFinite(wait) && wait > 0 ? wait : undefined)
  }

  return data as T
}

export const api = {
  // ===== Jobs =====
  /** This server's upload limits (contracts/fixtures/job-upload.v1.json limits_endpoint). */
  uploadLimits: () => request<import('./video-upload.ts').UploadLimits>('/api/jobs/upload'),
  createJob: (url: string) =>
    request<import('@/types').StartJobResult>('/api/jobs', {
      method: 'POST',
      json: { url },
    }),

  createJobsBatch: (urls: string[]) =>
    request<import('@/types').BatchStartResult>('/api/jobs/batch', {
      method: 'POST',
      json: { urls },
    }),

  retryJob: (params: { url?: string; history_id?: number }) =>
    request<import('@/types').StartJobResult>('/api/jobs/retry', {
      method: 'POST',
      json: params,
    }),

  getQueueStats: () => request<import('@/types').QueueStats>('/api/jobs/queue'),

  listJobs: () =>
    request<{ jobs: import('@/types').Job[] }>('/api/jobs'),

  getJob: (jobId: string) =>
    request<import('@/types').Job>(`/api/jobs/${encodeURIComponent(jobId)}`),

  cancelJob: (jobId: string) =>
    request<{ status: string; job_id: string }>(
      `/api/jobs/${encodeURIComponent(jobId)}`,
      { method: 'DELETE' },
    ),

  deleteJobEntry: (jobId: string) =>
    request<{ status: string; job_id: string }>(
      `/api/jobs/${encodeURIComponent(jobId)}/delete`,
      { method: 'DELETE' },
    ),

  setJobPriority: (jobId: string, priority: number) =>
    request<{ job_id: string; priority: number }>(
      `/api/jobs/${encodeURIComponent(jobId)}/priority`,
      { method: 'PATCH', json: { priority } },
    ),

  // ===== Tasks (unified dashboard) =====
  listTasks: (params: {
    scope?: 'mine' | 'all'
    state?: import('@/types').TaskStateGroup
    limit?: number
    offset?: number
  }) => {
    const q = new URLSearchParams()
    if (params.scope) q.set('scope', params.scope)
    if (params.state) q.set('state', params.state)
    if (params.limit !== undefined) q.set('limit', String(params.limit))
    if (params.offset !== undefined) q.set('offset', String(params.offset))
    return request<{
      tasks: import('@/types').Job[]
      counts: Record<string, number>
    }>(`/api/tasks?${q.toString()}`)
  },

  bulkTaskAction: (action: import('@/types').BulkAction, ids: string[]) =>
    request<import('@/types').BulkResult>('/api/tasks/bulk', {
      method: 'POST',
      json: { action, ids },
    }),

  // ===== History =====
  getHistory: (params?: {
    limit?: number
    offset?: number
    status?: string
    search?: string
    /** Leave out the failures this account closed on Home. */
    hideDismissed?: boolean
  }) => {
    const q = new URLSearchParams()
    if (params?.limit !== undefined) q.set('limit', String(params.limit))
    if (params?.offset !== undefined) q.set('offset', String(params.offset))
    if (params?.status) q.set('status', params.status)
    if (params?.search) q.set('search', params.search)
    if (params?.hideDismissed) q.set('hide_dismissed', '1')
    const qs = q.toString()
    return request<import('@/types').Paginated<import('@/types').HistoryEntry>>(
      `/api/history${qs ? `?${qs}` : ''}`,
    )
  },

  getHistoryItem: (id: number) =>
    request<import('@/types').HistoryEntry>(`/api/history/${id}`),

  /** Closes a failed import on Home for this account, on every device. Keeps the entry. */
  dismissHistoryFailure: (id: number) =>
    request<{ status: string; id: number; dismissed: number }>(`/api/history/${id}/dismiss`, {
      method: 'POST',
    }),

  deleteHistoryItem: (id: number) =>
    request<{ status: string; id: number }>(`/api/history/${id}`, {
      method: 'DELETE',
    }),

  bulkDelete: (params: { history_ids?: number[]; job_ids?: string[] }) =>
    request<{
      status: string
      deleted_count: number
      deleted_history: number
      deleted_jobs: number
    }>('/api/history/bulk-delete', { method: 'POST', json: params }),

  reuploadRecipe: (historyId: number, target?: string) =>
    request<import('@/types').ReuploadResult>(
      `/api/history/${historyId}/reupload`,
      { method: 'POST', json: target ? { target } : {} },
    ),

  // ===== Combined recipes view =====
  getRecipes: (params?: {
    limit?: number
    offset?: number
    status?: string
    search?: string
  }) => {
    const q = new URLSearchParams()
    if (params?.limit !== undefined) q.set('limit', String(params.limit))
    if (params?.offset !== undefined) q.set('offset', String(params.offset))
    if (params?.status) q.set('status', params.status)
    if (params?.search) q.set('search', params.search)
    const qs = q.toString()
    return request<import('@/types').Paginated<import('@/types').CombinedItem>>(
      `/api/recipes${qs ? `?${qs}` : ''}`,
    )
  },

  // ===== Pending uploads / approvals =====
  getPendingUploads: () =>
    request<{ pending_uploads: import('@/types').PendingUpload[] }>(
      '/api/pending-uploads',
    ),

  getPendingUpload: (uploadId: string) =>
    request<import('@/types').PendingUpload>(
      `/api/pending-uploads/${encodeURIComponent(uploadId)}`,
    ),

  confirmPendingUpload: (
    uploadId: string,
    opts?: {
      selected_image_index?: number | null
      recipe?: import('@/types').RecipeData
    },
  ) => {
    const json: Record<string, unknown> = {}
    if (opts?.selected_image_index !== undefined && opts.selected_image_index !== null) {
      json.selected_image_index = opts.selected_image_index
    }
    if (opts?.recipe) {
      json.recipe = opts.recipe
    }
    return request<{ status: string; upload_id: string; job_id: string }>(
      `/api/pending-uploads/${encodeURIComponent(uploadId)}/confirm`,
      { method: 'POST', json },
    )
  },

  addPendingUploadImage: (uploadId: string, file: File) => {
    const form = new FormData()
    form.append('image', file)
    return request<import('@/types').CandidateImage>(
      `/api/pending-uploads/${encodeURIComponent(uploadId)}/image`,
      { method: 'POST', body: form },
    )
  },

  cancelPendingUpload: (uploadId: string) =>
    request<{ status: string; upload_id: string; job_id: string }>(
      `/api/pending-uploads/${encodeURIComponent(uploadId)}/cancel`,
      { method: 'POST', json: {} },
    ),

  // ===== Config =====
  getConfig: () => request<import('@/types').AppConfig>('/api/config'),

  // ===== AI providers =====
  aiProviders: () =>
    request<{
      providers: import('@/types').AiProvider[]
      api_types: Record<string, import('@/types').ApiTypeSpec>
      compatible_catalogs: Record<string, string>
      model_warning?: import('./settings-form.ts').ModelWarning | null
    }>('/api/ai/providers'),

  modelCatalog: (catalog: string, task: 'chat' | 'transcription' = 'chat') =>
    request<{ models: import('@/types').CatalogModel[] }>(
      `/api/ai/model-catalog?catalog=${encodeURIComponent(catalog)}&task=${task}`,
    ),

  saveConfig: (patch: Partial<import('@/types').AppConfig>) =>
    request<{ status: string; saved_keys: string[] }>('/api/config', {
      method: 'POST',
      json: patch,
    }),

  exportSettings: () =>
    request<import('@/types').SettingsExport>('/api/settings/export'),

  importSettings: (payload: unknown) =>
    request<{ status: string; message: string; imported_keys: string[] }>(
      '/api/settings/import',
      { method: 'POST', json: payload },
    ),

  // ===== Push notifications =====
  pushVapidKey: () => request<{ key: string }>('/api/push/vapid-key'),

  /** `lang` picks the language this device's notifications arrive in. */
  pushSubscribe: (subscription: PushSubscriptionJSON, lang?: string) =>
    request<{ status: string }>('/api/push/subscribe', {
      method: 'POST',
      json: { subscription, lang },
    }),

  /** Owner-only, and never a sign-in redirect: a language switch is best effort. */
  pushLanguage: (endpoint: string, lang: string) =>
    request<{ status: string }>('/api/push/language', {
      method: 'POST',
      json: { endpoint, lang },
      handle401: true,
    }),

  pushUnsubscribe: (endpoint: string) =>
    request<{ status: string }>('/api/push/unsubscribe', {
      method: 'POST',
      json: { endpoint },
    }),

  // ===== Session =====
  me: () => request<import('@/types').SessionUser>('/api/me'),
  setRecipeUnits: (units: import('./kitchen').UnitSystem) =>
    request<{ recipe_units: import('./kitchen').UnitSystem }>('/api/me', { method: 'PATCH', json: { recipe_units: units } }),

  // ===== Auth =====
  authStatus: () =>
    request<{
      auth_mode: 'local' | 'oidc'
      local_auth_enabled: boolean
      sso_enabled: boolean
      sso_provider_name: string
      setup_required: boolean
      mobile_auth_enabled: boolean
      auth_disabled: boolean
      /** An extension serves the email code sign-in. */
      email_auth?: boolean
    }>('/api/auth/status'),

  localLogin: (username: string, password: string) =>
    request<{ user: string; is_admin: boolean }>('/auth/local/login', {
      method: 'POST',
      json: { username, password },
      handle401: true,
    }),

  /** Ask for a sign-in code by email. A first sign-in creates the account. */
  emailCodeRequest: (email: string) =>
    request<{ ok: true; resend_in: number; code_length: number }>('/cloud/auth/request', {
      method: 'POST',
      json: { email },
      handle401: true,
    }),

  emailCodeVerify: (email: string, code: string) =>
    request<{ ok: true; new_account: boolean; free_import: string }>('/cloud/auth/verify', {
      method: 'POST',
      json: { email, code },
      handle401: true,
    }),

  // ===== User administration (admin only, local mode only) =====
  listUsers: () =>
    request<{ users: import('@/types').ManagedUser[]; admin_count: number }>(
      '/api/users',
    ),

  createUser: (username: string, password: string, isAdmin: boolean) =>
    request<{ user: import('@/types').ManagedUser }>('/api/users', {
      method: 'POST',
      json: { username, password, is_admin: isAdmin },
    }),

  setUserAdmin: (username: string, isAdmin: boolean) =>
    request<{ user: import('@/types').ManagedUser }>(
      `/api/users/${encodeURIComponent(username)}`,
      { method: 'PATCH', json: { is_admin: isAdmin } },
    ),

  resetUserPassword: (username: string, password: string) =>
    request<{ user: import('@/types').ManagedUser }>(
      `/api/users/${encodeURIComponent(username)}`,
      { method: 'PATCH', json: { password } },
    ),

  deleteUser: (username: string) =>
    request<{ status: string; username: string }>(
      `/api/users/${encodeURIComponent(username)}`,
      { method: 'DELETE' },
    ),

  // ===== Own account =====
  // handle401 is off: a 401 here means the session really is gone, and the
  // usual sign-in hand-off is the right answer. A wrong current password is a 403.
  // Local accounts confirm with their password, single sign-on ones with their username.
  deleteOwnAccount: (confirm: { password: string } | { username: string }) =>
    request<{ status: string; username: string }>('/api/me', {
      method: 'DELETE',
      json: confirm,
    }),

  changeOwnPassword: (currentPassword: string, newPassword: string) =>
    request<{ status: string }>('/api/me/password', {
      method: 'POST',
      json: { current_password: currentPassword, new_password: newPassword },
    }),

  // ===== First-run setup =====
  // Only answers while the instance has no account; 409 once one exists.
  setupInfo: () =>
    request<{ suggested_username: string; adopting: string | null }>('/api/setup'),

  createFirstAccount: (
    username: string,
    password: string,
    confirmPassword: string,
  ) =>
    request<{ user: string; is_admin: boolean }>('/api/setup', {
      method: 'POST',
      json: { username, password, confirm_password: confirmPassword },
    }),
}
