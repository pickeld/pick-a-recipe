import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'

import type { Ingredient, Recipe, StepTimer } from '@/lib/kitchen'
import { ingredientText, recipeDirection } from '@/lib/kitchen-format'
import { on as onAppEvent } from '@/lib/native/bridge'
import { isPageVisible, platform, subscribePageVisibility, type VoiceLang, type VoiceStatus } from '@/lib/platform'
import { timerBackend } from '@/lib/timer-backend'
import { togglePause } from '@/lib/timer-store'
import { findIngredient } from '@/lib/voice-commands'
import {
  AUTO_LISTEN_MS,
  createVoiceMachine,
  stepPlan,
  watchHidden,
  watchStatus,
  type VoiceHint,
  type VoiceHost,
  type VoicePage,
  type VoiceState,
} from '@/lib/voice-cook-machine'
import { startStepTimer, useStepTimerLabel } from '@/components/kitchen/timer-label'

export type { VoiceHint, VoiceState } from '@/lib/voice-cook-machine'

const AUTO_LISTEN_KEY = 'cook-voice-listen-after-step'
const PAGE: VoicePage = {
  isVisible: isPageVisible,
  subscribeVisibility: subscribePageVisibility,
  onResumed: (listener) => onAppEvent('appResumed', listener),
}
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
  const latest = useRef({ autoListen, status })
  latest.current = { autoListen, status }
  const loaded = !!recipe
  // The turn and status counters live in the machine; it reads this render's values through `host`.
  const host = useRef<VoiceHost | null>(null)
  const [machine] = useState(() => createVoiceMachine(platform.voice, () => host.current!))

  useEffect(() => {
    // The language comes from the recipe: asking before it loads would ask for English.
    if (!supported || !loaded) return
    const unwatch = watchStatus(PAGE, () => machine.checkStatus(lang))
    return () => {
      machine.cancelStatus()
      unwatch()
    }
  }, [machine, supported, loaded, lang])

  useEffect(() => {
    if (!enabled) return
    const offVisible = watchHidden(PAGE, machine.halt)
    return () => {
      offVisible()
      machine.release()
    }
  }, [machine, enabled])

  useEffect(() => {
    if (!heard) return
    const id = setTimeout(() => setHeard(''), HEARD_MS)
    return () => clearTimeout(id)
  }, [heard])

  const timerSpeech = (timer: StepTimer) => {
    if (timer.max_seconds) return say('voice.minutesRange', { min: Math.round(timer.seconds / 60), max: Math.round(timer.max_seconds / 60) })
    if (timer.seconds < 60) return say('voice.seconds', { count: timer.seconds })
    return say('voice.minutes', { count: Math.round(timer.seconds / 60) })
  }

  const stepSpeech = finished
    ? say('cook.enjoy')
    : step ? [step.section, step.text, step.timers[0] && say('voice.timer', { duration: timerSpeech(step.timers[0]) })].filter(Boolean).join('. ') : ''

  /** Throws when the timer can't be changed: the machine shows `timerFailed`. */
  const timerReply = (start: boolean): string => {
    const timers = step?.timers ?? []
    if (!timers.length) return say('voice.noTimer')
    const owned = timerBackend().getSnapshot()
    const name = recipe?.name ?? ''
    const find = (timer: StepTimer) => owned.find((k) => !k.done && k.recipe === name && k.label === (timer.label || chipLabel(timer)))
    if (!start) {
      const running = timers.map(find).find((k) => k && k.pausedLeft === null)
      if (!running) return say('voice.noRunningTimer')
      togglePause(running.id)
      return say('voice.timerPaused')
    }
    for (const timer of timers) {
      const owner = find(timer)
      if (owner && owner.pausedLeft === null) continue
      if (owner) togglePause(owner.id)
      else startStepTimer(timer, chipLabel(timer), name)
      return say('voice.timerStarted', { duration: timerSpeech(timer) })
    }
    return say('voice.timerRunning')
  }

  const howMuchReply = (query: string): string => {
    const refs = step?.ingredient_refs ?? []
    const all = recipe?.ingredients ?? []
    const ordered: Ingredient[] = [...all.filter((i) => refs.includes(i.position)), ...all.filter((i) => !refs.includes(i.position))]
    const found = findIngredient(query, ordered)
    if (!found) return say('voice.notFound', { name: query })
    const { amount, rest } = ingredientText(found, dir)
    return [amount, rest].filter(Boolean).join(' ')
  }

  host.current = {
    lang: () => lang,
    status: () => latest.current.status,
    canCheckStatus: () => supported && loaded,
    setStatus,
    setState,
    setHint,
    setHeard,
    setReply,
    go,
    stepSpeech: () => stepSpeech,
    timerReply,
    howMuchReply,
    helpReply: () => say('voice.help'),
  }

  // Each step is read when it appears; the optional listening window opens once it has been read.
  const readStep = () => {
    const plan = recipe && stepPlan({ status, stepSpeech, autoListen: latest.current.autoListen, finished })
    if (!plan) return
    setReply('')
    if (plan.speak) void machine.speak(stepSpeech, plan.listen)
    else if (plan.listen) void machine.listen(AUTO_LISTEN_MS, true)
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
    tapMic: () => machine.tapMic(state),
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
