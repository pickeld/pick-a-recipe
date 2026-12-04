/**
 * The server sends a job's stage_message in English (pipeline.py reporter.update, ui/job_manager.py,
 * ui/database.py), and other clients read that text, so the web translates it here instead. A message this
 * module does not know is shown as the server sent it.
 */

type Translate = (key: string, options?: Record<string, string>) => string

const EXACT: Record<string, string> = {
  'Starting...': 'starting',
  'Fetching video information...': 'fetchingVideo',
  'Downloading video...': 'downloadingVideo',
  'Video downloaded successfully': 'videoDownloaded',
  'Speech to text is off': 'speechOff',
  'No audio; reading the on-screen text': 'noAudio',
  'Transcribing audio...': 'transcribing',
  'Using cached transcription': 'cachedTranscription',
  'Could not read the audio; reading the on-screen text': 'audioUnreadable',
  'Audio transcribed': 'transcribed',
  'Extracting on-screen text...': 'extractingVisual',
  'Using cached visual text': 'cachedVisual',
  'Visual text extracted': 'visualExtracted',
  'Extracting dish image candidates...': 'extractingImages',
  'Using cached dish images': 'cachedImages',
  'Image candidates extracted': 'imagesExtracted',
  "Looking for the creator's written recipe...": 'lookingForWritten',
  'Creating recipe with AI...': 'creatingRecipe',
  'Recipe created successfully': 'recipeCreated',
  'Recipe created (upload skipped)': 'uploadSkipped',
  'Fetching recipe page...': 'fetchingPage',
  'Extracting recipe content...': 'extractingContent',
  'Recipe content extracted': 'contentExtracted',
  'Downloading recipe image...': 'downloadingImage',
  'Image ready': 'imageReady',
  'No image found': 'noImage',
  'Normalising recipe with AI...': 'normalising',
  'Recipe normalised successfully': 'normalised',
  'Waiting for your confirmation...': 'awaitingConfirmation',
  'Uploading approved recipe...': 'uploadingApproved',
  'Recovered; waiting to retry': 'recovered',
  'Waiting in queue...': 'waitingInQueue',
  'Queued — starting soon...': 'queuedSoon',
}

// Messages with a value in them. Named groups become the translation's {{params}}.
const PATTERNS: ReadonlyArray<readonly [RegExp, string]> = [
  [/^Queued — position (?<position>[\s\S]+)$/, 'queued'],
  [/^Video: (?<title>[\s\S]+)$/, 'video'],
  [/^Page: (?<title>[\s\S]+)$/, 'page'],
  [/^Warning: Could not extract visual text: (?<error>[\s\S]*)$/, 'visualFailed'],
  [/^Warning: Could not extract image: (?<error>[\s\S]*)$/, 'imageFailed'],
  [/^Uploading to (?<targets>[\s\S]+)\.\.\.$/, 'uploading'],
  [/^Recipe uploaded successfully to (?<target>[\s\S]+)!$/, 'uploaded'],
  [/^Uploaded to (?<target>[\s\S]+?)\. Failed: (?<failures>[\s\S]*)$/, 'partlyUploaded'],
]

/** The i18n key and params for a server stage message, or null when the message is unknown. */
export function stageMessageKey(message: string): { key: string; params: Record<string, string> } | null {
  if (Object.hasOwn(EXACT, message)) return { key: `job.stageMessage.${EXACT[message]}`, params: {} }
  for (const [pattern, key] of PATTERNS) {
    const match = pattern.exec(message)
    if (match) return { key: `job.stageMessage.${key}`, params: { ...match.groups } }
  }
  return null
}

// Upload target names the server puts in a message (uploaders.TARGET_LABELS joined by ' & ', 'no target' when
// there is none, ui/app.py's 'recipe manager' fallback). Product names such as Mealie stay as they are.
const TARGET_NAMES: Record<string, string> = {
  library: 'library',
  'no target': 'noTarget',
  'recipe manager': 'recipeManager',
}
const TARGET_PARAMS = ['targets', 'target']

function targetText(targets: string, t: Translate): string {
  return targets
    .split(' & ')
    .map((part) => {
      const name = part.trim().toLowerCase()
      return Object.hasOwn(TARGET_NAMES, name) ? t(`job.stageMessage.targetNames.${TARGET_NAMES[name]}`) : part
    })
    .join(t('job.stageMessage.targetNames.joiner'))
}

/** A server stage message in the UI language; an unknown one as the server sent it. */
export function stageMessageText(message: string, t: Translate): string {
  const found = stageMessageKey(message)
  if (!found) return message
  const params = { ...found.params }
  for (const name of TARGET_PARAMS) if (params[name] !== undefined) params[name] = targetText(params[name], t)
  return t(found.key, params)
}
