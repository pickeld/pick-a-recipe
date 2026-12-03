/**
 * When a waiting service worker (a new deploy) takes over. A visible tab asks the user; a hidden tab
 * applies it, unless a kitchen timer would be lost: web timers live in memory, so a reload drops them.
 * Pure: main.tsx wires it to the worker, the page visibility and the timer store.
 */

export type UpdateDecision = 'none' | 'prompt' | 'apply' | 'wait'

export interface UpdateState {
  /** A new worker is installed and waiting. */
  pending: boolean
  visible: boolean
  /** A kitchen timer is running or paused: a reload would lose it. */
  timersActive: boolean
}

export function decideUpdate({ pending, visible, timersActive }: UpdateState): UpdateDecision {
  if (!pending) return 'none'
  if (visible) return 'prompt'
  return timersActive ? 'wait' : 'apply'
}

export interface UpdateEnv {
  isVisible(): boolean
  timersActive(): boolean
  /** Shows the "new version" prompt. It must stay up until acted on: it is shown once per update. */
  prompt(): void
  /** Activates the waiting worker and reloads. */
  apply(): void
}

/** Feed it events; it prompts or applies at most once per pending update. */
export function createUpdateController(env: UpdateEnv) {
  let pending = false
  let prompted = false
  let applied = false

  function check() {
    if (applied) return
    const decision = decideUpdate({ pending, visible: env.isVisible(), timersActive: env.timersActive() })
    if (decision === 'prompt') {
      if (prompted) return
      prompted = true
      env.prompt()
    } else if (decision === 'apply') {
      applied = true
      env.apply()
    }
  }

  return {
    /** The worker reported a waiting update. */
    needRefresh() {
      pending = true
      check()
    },
    /** Visibility or the timers changed. */
    check,
    get pending() {
      return pending && !applied
    },
  }
}
