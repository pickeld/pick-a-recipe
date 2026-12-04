/** The job URL of an uploaded video is "upload:<token>" (ui/video_upload.py URL_PREFIX), never a link. */
export const UPLOAD_PREFIX = 'upload:'

// The title the server gives an upload that came with no title and no file name (ui/video_upload.py run_job).
const SERVER_UPLOAD_TITLE = 'Uploaded video'

export function isUploadSource(url: string | null | undefined): boolean {
  return typeof url === 'string' && url.startsWith(UPLOAD_PREFIX)
}

/**
 * What to call a job or history entry: its recipe name, then its title. An uploaded video without either
 * (queued, before the server reads the title or file name) is "Uploaded video" in the user's language, never
 * its raw "upload:<token>" source. Anything else returns null, so the caller picks its own fallback.
 */
export function jobTitle(
  item: { url?: string | null; video_title?: string | null; recipe_name?: string | null },
  t: (key: string) => string,
): string | null {
  const name = item.recipe_name?.trim() || item.video_title?.trim()
  if (isUploadSource(item.url) && (!name || name === SERVER_UPLOAD_TITLE || name.startsWith(UPLOAD_PREFIX))) {
    return t('job.uploadedVideo')
  }
  return name || null
}

/** The source line under a job's title: the URL, or nothing for an upload. */
export function jobSource(url: string | null | undefined): string {
  return url && !isUploadSource(url) ? url : ''
}
