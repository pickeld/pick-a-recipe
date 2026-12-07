/**
 * The translation key for a failed own-photo upload.
 *
 * The server's `code` picks a specific message; anything else (a network
 * error, an unknown code, a server without codes) gets the generic one, so a
 * Hebrew user never sees the server's English `error` text.
 */
export const OWN_PHOTO_ERROR_KEYS: Readonly<Record<string, string>> = {
  too_many_photos: 'tasks.ownPhotoTooMany',
  upload_not_pending: 'tasks.ownPhotoNotPending',
  no_image: 'tasks.ownPhotoMissing',
  invalid_image: 'tasks.ownPhotoInvalid',
}

export function ownPhotoErrorKey(err: unknown): string {
  const code = (err as { code?: unknown } | null | undefined)?.code
  if (typeof code === 'string' && Object.hasOwn(OWN_PHOTO_ERROR_KEYS, code)) {
    return OWN_PHOTO_ERROR_KEYS[code]
  }
  return 'tasks.ownPhotoFailed'
}
