import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { Ingredient, Recipe, StepTimer } from '@/lib/kitchen'
import { ingredientText, recipeDirection } from '@/lib/kitchen-format'
import { on as onAppEvent } from '@/lib/native/bridge'
import { isPageVisible, platform, subscribePageVisibility, VoiceError, type VoiceErrorCode, type VoiceLang, type VoiceStatus } from '@/lib/platform'
import { timerBackend } from '@/lib/timer-backend'
import { togglePause } from '@/lib/timer-store'
import { findIngredient, parseCommands, type VoiceCommand } from '@/lib/voice-commands'
import { startStepTimer, useStepTimerLabel } from '@/components/kitchen/timer-label'

export type VoiceState = 'idle' | 'speaking' | 'listening' | 'processing'
export type VoiceHint = VoiceErrorCode | 'timerFailed' | 'downloading'

const AUTO_LISTEN_KEY = 'cook-voice-listen-after-step'
const TAP_LISTEN_MS = 8000
const AUTO_LISTEN_MS = 6000
const HEARD_MS = 4000

function readAutoListen(): boolean {
  try {
    return localStorage.getItem(AUTO_LISTEN_KEY) === '1'
  } catch {
    return false
  }
}

function saveAutoListen(value: boolean) {
  try {
    localStorage.setItem(AUTO_LISTEN_KEY, value ? '1' : '0')
  } catch {
    // Private mode: remembered for this visit only.
  }
}

export type VoiceCook = ReturnType<typeof useVoiceCook>

/**
 * Hands-free cook mode: reads each step aloud and acts on spoken commands, through the app's on-device speech.
 * Transcripts stay in this page: never logged, never sent.
 */
export function useVoiceCook({ recipe, index, finished, go }: {
  recipe: Recipe | null
  index: number
  finished: boolean
  go: (delta: number) => void
}) {
  const { i18n } = useTranslation()
  const chipLabel = useStepTimerLabel()
  const dir = recipe ? recipeDirection(recipe) : undefined
  const step = recipe?.steps[index]
  const lang: VoiceLang = dir === 'rtl' ? 'he' : 'en'
  const say = useMemo(() => i18n.getFixedT(lang), [i18n, lang])
  const [supported] = useState(platform.voice.isAvailable)
  const [status, setStatus] = useState<VoiceStatus | null>(null)
  const [enabled, setEnabled] = useState(false)
  const [state, setState] = useState<VoiceState>('idle')
  const [heard, setHeard] = useState('')
  const [reply, setReply] = useState('')
  const [hint, setHint] = useState<VoiceHint | null>(null)
  const [autoListen, setAutoListenState] = useState(readAutoListen)
  // Bumped by every speak, listen and stop: a reply to an older turn is dropped.
  const turn = useRef(0)
  const latest = useRef({ autoListen, status })
  latest.current = { autoListen, status }
  // True while a listen is open on the native side, so a speak can close it first: never both at once.
  const listening = useRef(false)
  // Bumped by every status request: only the newest reply lands, so a late one for the other language can't win.
  const statusRequest = useRef(0)
  const loaded = !!recipe

  const checkStatus = (forLang: VoiceLang) => {
    const mine = ++statusRequest.current
    void platform.voice.status(forLang).then((next) => {
      if (mine === statusRequest.current) setStatus(next)
    })
  }
  const refresh = () => {
    if (supported && loaded) checkStatus(lang)
  }

  useEffect(() => {
    // The language comes from the recipe: asking before it loads would ask for English.
    if (!supported || !loaded) return
    const recheck = () => checkStatus(lang)
    recheck()
    const offVisible = subscribePageVisibility(() => { if (isPageVisible()) recheck() })
    const offResumed = onAppEvent('appResumed', recheck)
    return () => {
      statusRequest.current += 1
      offVisible()
      offResumed()
    }
  }, [supported, loaded, lang])

  const halt = () => {
    turn.current += 1
    listening.current = false
    platform.voice.stop()
    setState('idle')
  }

  useEffect(() => {
    if (!enabled) return
    const offVisible = subscribePageVisibility(() => {
      if (isPageVisible()) return
      turn.current += 1
      listening.current = false
      platform.voice.stop()
      setState('idle')
    })
    return () => {
      offVisible()
      turn.current += 1
      listening.current = false
      platform.voice.stop()
    }
  }, [enabled])

  useEffect(() => {
    if (!heard) return
    const id = setTimeout(() => setHeard(''), HEARD_MS)
    return () => clearTimeout(id)
  }, [heard])

  /** `quiet` for the window after each step: silence there is no error. */
  const fail = (error: unknown, quiet = false) => {
    const code = error instanceof VoiceError ? error.code : 'failed'
    setState('idle')
    if (code === 'stopped' || (quiet && (code === 'timeout' || code === 'no_match'))) return
    setHint(code)
    if (code === 'permission_denied' || code === 'unavailable') refresh()
  }

  const timerSpeech = (timer: StepTimer) => {
    if (timer.max_seconds) return say('voice.minutesRange', { min: Math.round(timer.seconds / 60), max: Math.round(timer.max_seconds / 60) })
    if (timer.seconds < 60) return say('voice.seconds', { count: timer.seconds })
    return say('voice.minutes', { count: Math.round(timer.seconds / 60) })
  }

  const stepSpeech = finished
    ? say('cook.enjoy')
    : step ? [step.section, step.text, step.timers[0] && say('voice.timer', { duration: timerSpeech(step.timers[0]) })].filter(Boolean).join('. ') : ''

  async function speak(text: string, thenListen = false) {
    const mine = ++turn.current
    // A step can change while a listen is open (an on-screen Next during the window after a step): close it first,
    // so the recognizer never hears the reading. Its `stopped` reply belongs to an older turn and is dropped.
    if (listening.current) {
      listening.current = false
      platform.voice.stop()
    }
    setState('speaking')
    try {
      const { interrupted } = await platform.voice.speak(text, lang)
      if (mine !== turn.current) return
      setState('idle')
      if (thenListen && !interrupted) void listen(AUTO_LISTEN_MS, true)
    } catch (error) {
      if (mine === turn.current) fail(error)
    }
  }

  async function listen(maxMs: number, quiet = false) {
    const mine = ++turn.current
    setHint(null)
    setHeard('')
    setReply('')
    setState('listening')
    listening.current = true
    try {
      const { transcript, alternatives } = await platform.voice.listen(lang, maxMs)
      if (mine !== turn.current) return
      listening.current = false
      setHeard(transcript)
      setState('processing')
      // The step may have changed while listening (an on-screen Next with read-aloud off): act on the step shown now.
      actNow.current(parseCommands([transcript, ...alternatives]))
    } catch (error) {
      if (mine !== turn.current) return
      listening.current = false
      fail(error, quiet)
    }
  }

  const answer = (text: string) => {
    setReply(text)
    if (latest.current.status?.speak) void speak(text)
    else setState('idle')
  }

  const timerCommand = (start: boolean) => {
    const timers = step?.timers ?? []
    if (!timers.length) return answer(say('voice.noTimer'))
    const owned = timerBackend().getSnapshot()
    const name = recipe?.name ?? ''
    const find = (timer: StepTimer) => owned.find((k) => !k.done && k.recipe === name && k.label === (timer.label || chipLabel(timer)))
    try {
      if (!start) {
        const running = timers.map(find).find((k) => k && k.pausedLeft === null)
        if (!running) return answer(say('voice.noRunningTimer'))
        togglePause(running.id)
        return answer(say('voice.timerPaused'))
      }
      for (const timer of timers) {
        const owner = find(timer)
        if (owner && owner.pausedLeft === null) continue
        if (owner) togglePause(owner.id)
        else startStepTimer(timer, chipLabel(timer), name)
        return answer(say('voice.timerStarted', { duration: timerSpeech(timer) }))
      }
      return answer(say('voice.timerRunning'))
    } catch {
      setState('idle')
      setHint('timerFailed')
    }
  }

  const howMuch = (query: string) => {
    const refs = step?.ingredient_refs ?? []
    const all = recipe?.ingredients ?? []
    const ordered: Ingredient[] = [...all.filter((i) => refs.includes(i.position)), ...all.filter((i) => !refs.includes(i.position))]
    const found = findIngredient(query, ordered)
    if (!found) return answer(say('voice.notFound', { name: query }))
    const { amount, rest } = ingredientText(found, dir)
    answer([amount, rest].filter(Boolean).join(' '))
  }

  function act(command: VoiceCommand) {
    switch (command.kind) {
      case 'next':
      case 'back':
        setState('idle')
        return go(command.kind === 'next' ? 1 : -1)
      case 'repeat':
        return answer(stepSpeech)
      case 'stop':
        return halt()
      case 'startTimer':
      case 'stopTimer':
        return timerCommand(command.kind === 'startTimer')
      case 'howMuch':
        return howMuch(command.query)
      default:
        return answer(say('voice.help'))
    }
  }
  const actNow = useRef(act)
  actNow.current = act

  // Each step is read when it appears; the optional listening window opens once it has been read.
  const readStep = () => {
    if (!recipe || !status || !stepSpeech) return
    const listenAfter = latest.current.autoListen && status.listen && !finished
    setReply('')
    if (status.speak) void speak(stepSpeech, listenAfter)
    else if (listenAfter) void listen(AUTO_LISTEN_MS, true)
  }
  useEffect(() => {
    if (enabled) readStep()
    // Only a new step, or voice turning on, reads it again: `status` is refreshed in place on every resume.
    // oxlint-disable-next-line react-hooks/exhaustive-deps -- readStep is new each render; these are what it reads
  }, [enabled, index, finished, stepSpeech, status?.speak, status?.listen])

  const offered = !!recipe && !!status && (status.speak || status.listen)
  return {
    offered,
    enabled: enabled && offered,
    state,
    status,
    lang,
    dir,
    heard,
    reply,
    hint,
    autoListen,
    toggle: () => {
      setHint(null)
      setReply('')
      setState('idle')
      setEnabled((value) => !value)
    },
    tapMic: () => (state === 'listening' ? halt() : void listen(TAP_LISTEN_MS)),
    setAutoListen: (value: boolean) => {
      saveAutoListen(value)
      setAutoListenState(value)
    },
    downloadModel: async () => {
      try {
        await platform.voice.downloadModel(lang)
        setHint('downloading')
      } catch {
        setHint('failed')
      }
    },
  }
}
