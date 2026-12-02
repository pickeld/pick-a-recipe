/**
 * React adapter for the kitchen timers in lib/timer-backend. They keep running while the user moves
 * between pages, so the recipe page and cook mode share them.
 */
import { useSyncExternalStore } from 'react'

import { platform } from '@/lib/platform'
import { timerBackend, type KitchenTimer, type TimerError } from '@/lib/timer-backend'

export type { KitchenTimer }

/** The commands throw a TimerError when the timer's owner cannot be reached. */
export const startTimer = (seconds: number, label: string, recipe = '') => timerBackend().start(seconds, label, recipe)
export const togglePause = (id: string) => timerBackend().togglePause(id)
export const addTime = (id: string, seconds: number) => timerBackend().addTime(id, seconds)
export const removeTimer = (id: string) => timerBackend().remove(id)

/** Completion (web-owned timers only: the app alerts for its own) and failure handlers; returns the cleanup. */
export function watchTimers(onDone: (t: KitchenTimer) => void, onError: (error: TimerError) => void): () => void {
  const backend = timerBackend()
  return backend.subscribe(() => {}, backend.ownsAlerts ? undefined : onDone, onError)
}

export function remaining(t: KitchenTimer): number {
  if (t.done) return 0
  return Math.max(0, (t.pausedLeft ?? t.endsAt - Date.now()) / 1000)
}

// Bumped on every tick so countdowns re-render even when the list is unchanged.
let version = 0
const listeners = new Set<() => void>()
let detach: (() => void) | null = null

function subscribe(listener: () => void) {
  listeners.add(listener)
  detach ??= timerBackend().subscribe(() => {
    version += 1
    for (const l of [...listeners]) l()
  })
  return () => {
    listeners.delete(listener)
    if (listeners.size === 0) {
      detach?.()
      detach = null
    }
  }
}

export function useTimers(): { timers: readonly KitchenTimer[]; version: number } {
  const list = useSyncExternalStore(subscribe, () => timerBackend().getSnapshot())
  const v = useSyncExternalStore(subscribe, () => version)
  return { timers: list, version: v }
}

export function beep() {
  try {
    const AudioCtx = window.AudioContext ?? (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext
    const ctx = new AudioCtx()
    for (let i = 0; i < 3; i++) {
      const osc = ctx.createOscillator()
      const gain = ctx.createGain()
      osc.frequency.value = 880
      gain.gain.setValueAtTime(0.2, ctx.currentTime + i * 0.4)
      gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + i * 0.4 + 0.3)
      osc.connect(gain).connect(ctx.destination)
      osc.start(ctx.currentTime + i * 0.4)
      osc.stop(ctx.currentTime + i * 0.4 + 0.3)
    }
    setTimeout(() => void ctx.close(), 2000)
  } catch {
    // No audio: the toast and vibration still fire.
  }
  void platform.haptic.play('warning')
}
