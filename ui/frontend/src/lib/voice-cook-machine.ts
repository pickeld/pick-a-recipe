import { VoiceError, type VoiceErrorCode, type VoiceHeard, type VoiceLang, type VoiceStatus } from './platform.ts'
import { parseCommands, type VoiceCommand } from './voice-commands.ts'

export type VoiceState = 'idle' | 'speaking' | 'listening' | 'processing'
export type VoiceHint = VoiceErrorCode | 'timerFailed' | 'downloading'

export const TAP_LISTEN_MS = 8000
export const AUTO_LISTEN_MS = 6000
/** A cold app may answer the first status before its speech engine has bound: that answer is asked again once, this much later. */
export const STATUS_RECHECK_MS = 4000

/** The part of `platform.voice` the machine drives. */
export type VoicePort = {
  status: (lang: VoiceLang) => Promise<VoiceStatus>
  speak: (text: string, lang: VoiceLang) => Promise<{ interrupted: boolean }>
  listen: (lang: VoiceLang, maxMs: number) => Promise<VoiceHeard>
  stop: () => unknown
}

/** What the hook gives the machine: its setters, and the latest render's values (read at call time). */
export type VoiceHost = {
  lang: () => VoiceLang
  /** The last status that landed, for `answer`. */
  status: () => VoiceStatus | null
  /** False until voice is supported and the recipe has loaded. */
  canCheckStatus: () => boolean
  setStatus: (status: VoiceStatus) => void
  setState: (state: VoiceState) => void
  setHint: (hint: VoiceHint | null) => void
  setHeard: (text: string) => void
  setReply: (text: string) => void
  go: (delta: number) => void
  stepSpeech: () => string
  /** Starts or pauses the step's timer and says what happened; throws when the timer can't be changed. */
  timerReply: (start: boolean) => string
  howMuchReply: (query: string) => string
  helpReply: () => string
}

export type VoiceMachine = ReturnType<typeof createVoiceMachine>

/**
 * The cook-mode voice turns, outside React so they can be tested. Every speak, listen and stop bumps the turn:
 * a reply to an older turn is dropped. Every status request bumps its own counter: only the newest reply lands.
 */
export function createVoiceMachine(voice: VoicePort, host: () => VoiceHost) {
  let turn = 0
  // True while a listen is open on the native side, so a speak can close it first: never both at once.
  let listening = false
  let statusRequest = 0
  let recheck: ReturnType<typeof setTimeout> | undefined
  let rechecked = false

  const checkStatus = (lang: VoiceLang) => {
    const mine = ++statusRequest
    void voice.status(lang).then((next) => {
      if (mine !== statusRequest) return
      host().setStatus(next)
      // A speech engine still binding (a cold start, or one just restarted) answers speak:false: ask once more.
      if (next.speak || rechecked) return
      rechecked = true
      clearTimeout(recheck) // only one re-check is ever pending, so cancelStatus always clears it
      recheck = setTimeout(refresh, STATUS_RECHECK_MS)
    })
  }
  const refresh = () => {
    if (host().canCheckStatus()) checkStatus(host().lang())
  }

  /** Ends the current turn on both sides without touching React state (unmount). */
  const release = () => {
    turn += 1
    listening = false
    voice.stop()
  }
  const halt = () => {
    release()
    host().setState('idle')
  }

  /** `quiet` for the window after each step: silence there is no error. `spoken`: the failure came from a speak. */
  const fail = (error: unknown, quiet = false, spoken = false) => {
    const code = error instanceof VoiceError ? error.code : 'failed'
    host().setState('idle')
    if (code === 'stopped' || (quiet && (code === 'timeout' || code === 'no_match'))) return
    host().setHint(code)
    // The speech engine went away: its rebind earns a fresh re-check. A listen's `unavailable` is the recognizer's.
    if (spoken && code === 'unavailable') rechecked = false
    if (code === 'permission_denied' || code === 'unavailable') refresh()
  }

  async function speak(text: string, thenListen = false) {
    const mine = ++turn
    // A step can change while a listen is open (an on-screen Next during the window after a step): close it first,
    // so the recognizer never hears the reading. Its `stopped` reply belongs to an older turn and is dropped.
    if (listening) {
      listening = false
      voice.stop()
    }
    host().setState('speaking')
    try {
      const { interrupted } = await voice.speak(text, host().lang())
      if (mine !== turn) return
      host().setState('idle')
      if (thenListen && !interrupted) void listen(AUTO_LISTEN_MS, true)
    } catch (error) {
      if (mine === turn) fail(error, false, true)
    }
  }

  async function listen(maxMs: number, quiet = false) {
    const mine = ++turn
    const h = host()
    h.setHint(null)
    h.setHeard('')
    h.setReply('')
    h.setState('listening')
    listening = true
    try {
      const { transcript, alternatives } = await voice.listen(h.lang(), maxMs)
      if (mine !== turn) return
      listening = false
      host().setHeard(transcript)
      host().setState('processing')
      // The step may have changed while listening (an on-screen Next with read-aloud off): act on the step shown now.
      act(parseCommands([transcript, ...alternatives]))
    } catch (error) {
      if (mine !== turn) return
      listening = false
      fail(error, quiet)
    }
  }

  const answer = (text: string) => {
    host().setReply(text)
    if (host().status()?.speak) void speak(text)
    else host().setState('idle')
  }

  function act(command: VoiceCommand) {
    const h = host()
    switch (command.kind) {
      case 'next':
      case 'back':
        h.setState('idle')
        return h.go(command.kind === 'next' ? 1 : -1)
      case 'repeat':
        return answer(h.stepSpeech())
      case 'stop':
        return halt()
      case 'startTimer':
      case 'stopTimer': {
        let text: string
        try {
          text = h.timerReply(command.kind === 'startTimer')
        } catch {
          h.setState('idle')
          h.setHint('timerFailed')
          return
        }
        return answer(text)
      }
      case 'howMuch':
        return answer(h.howMuchReply(command.query))
      default:
        return answer(h.helpReply())
    }
  }

  return {
    checkStatus,
    /** Drops any status reply still on its way. */
    cancelStatus: () => {
      statusRequest += 1
      clearTimeout(recheck)
    },
    refresh,
    halt,
    release,
    speak,
    listen,
    act,
    tapMic: (state: VoiceState) => (state === 'listening' ? halt() : void listen(TAP_LISTEN_MS)),
  }
}

/** How a newly shown step is voiced: read it (then listen when `listen`), or listen only; null when there is nothing to voice. */
export function stepPlan({ status, stepSpeech, autoListen, finished }: {
  status: VoiceStatus | null
  stepSpeech: string
  autoListen: boolean
  finished: boolean
}): { speak: boolean; listen: boolean } | null {
  if (!status || !stepSpeech) return null
  return { speak: status.speak, listen: autoListen && status.listen && !finished }
}

/** Why the mic isn't offered, and the one action that can fix it; null while it is offered. */
export function voiceNote(status: VoiceStatus | null): { message: 'noModel' | 'micOff' | 'unsupported'; action: 'download' | 'openSettings' | null } | null {
  if (!status || status.listen) return null
  const reason = status.listenReason
  if (reason === 'no_model') return { message: 'noModel', action: status.modelDownload ? 'download' : null }
  if (reason === 'permission') return { message: 'micOff', action: 'openSettings' }
  return { message: 'unsupported', action: null }
}

/** The translation key for a hint, whether it reads as an error, and whether it offers the app's settings. */
export function hintView(hint: VoiceHint): { key: string; error: boolean; openSettings: boolean } {
  if (hint === 'timerFailed') return { key: 'timers.failed', error: true, openSettings: false }
  if (hint === 'downloading') return { key: 'voice.downloading', error: false, openSettings: false }
  return { key: `voice.errors.${hint}`, error: true, openSettings: hint === 'permission_denied' }
}

/** The page's visibility and the app's resume event, injected so the wiring can be tested without a DOM. */
export type VoicePage = {
  isVisible: () => boolean
  subscribeVisibility: (listener: () => void) => () => void
  onResumed: (listener: () => void) => () => void
}

/** Checks the status now and again whenever the page shows or the app resumes: the permission may have changed. */
export function watchStatus(page: VoicePage, recheck: () => void): () => void {
  recheck()
  const offVisible = page.subscribeVisibility(() => { if (page.isVisible()) recheck() })
  const offResumed = page.onResumed(recheck)
  return () => {
    offVisible()
    offResumed()
  }
}

/** Calls `onHidden` whenever the page is hidden (another tab, the app in the background). */
export function watchHidden(page: Pick<VoicePage, 'isVisible' | 'subscribeVisibility'>, onHidden: () => void): () => void {
  return page.subscribeVisibility(() => { if (!page.isVisible()) onHidden() })
}
