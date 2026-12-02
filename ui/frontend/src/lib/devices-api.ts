/**
 * Admin client for an account's app sign-ins (/api/users/<username>/devices).
 */
import { ApiError, request } from '@/lib/api'

export interface AdminDevice {
  id: string
  label: string | null
  platform: 'ios' | 'android' | 'other'
  signed_in_at: number
  last_active_at: number
  expires_at: number
  current: boolean
}

// Under ['users'], so invalidating the account list refreshes these too.
export const deviceListKey = (username: string) => ['users', username, 'devices'] as const

const devicesPath = (username: string) => `/api/users/${encodeURIComponent(username)}/devices`

export const listDevices = (username: string) =>
  request<{ devices: AdminDevice[] }>(devicesPath(username))

export async function revokeDevice(username: string, familyId: string): Promise<void> {
  await request<null>(`${devicesPath(username)}/${encodeURIComponent(familyId)}`, {
    method: 'DELETE',
  })
}

/** The sign-in or its account is gone, so the list on screen is stale. */
export const isMissingDevice = (err: unknown) => err instanceof ApiError && err.status === 404
