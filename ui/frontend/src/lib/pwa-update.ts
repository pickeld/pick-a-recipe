/**
 * When a waiting service worker (a new deploy) takes over. A visible tab asks the user; a hidden tab
 * applies it, unless a kitchen timer would be lost: web timers live in memory, so a reload drops them.
 * Every open tab decides for itself: when another tab activates the new worker, this one reloads only
 * if it asked for the update or is hidden with no timers; otherwise it keeps the prompt up.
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
  /** Shows the "new version" prompt; its action calls `requestReload`. It must stay up until acted on. */
  prompt(): void
  /** Asks the waiting worker to activate (a no-op when no worker is waiting any more). */
  apply(): void
  /** Reloads this tab onto the active worker. */
  reload(): void
}

/** Feed it events; it prompts, applies and reloads at most once per update. */
export function createUpdateController(env: UpdateEnv) {
  let pending = false
  let prompted = false
  /** This tab asked the waiting worker to activate (hidden auto-apply or the user's Reload). */
  let requested = false
  /** A new worker took control of this tab while it still runs the old code. */
  let activated = false
  let reloaded = false

  function reload() {
    reloaded = true
    env.reload()
  }

  function showPrompt() {
    if (prompted) return
    prompted = true
    env.prompt()
  }

  function request() {
    requested = true
    env.apply()
  }

  function check() {
    if (reloaded) return
    const visible = env.isVisible()
    if (activated) {
      if (!visible && !env.timersActive()) reload()
      else if (visible) showPrompt()
      return
    }
    if (requested) return
    const decision = decideUpdate({ pending, visible, timersActive: env.timersActive() })
    if (decision === 'prompt') showPrompt()
    else if (decision === 'apply') request()
  }

  return {
    /** The worker reported a waiting update. After an apply that did not take, start over. */
    needRefresh() {
      pending = true
      if (requested) {
        requested = false
        prompted = false
      }
      check()
    },
    /** A new worker took control of this tab, activated by this tab or by another one. */
    workerChanged() {
      if (reloaded) return
      if (requested) return reload()
      activated = true
      check()
    },
    /** The user pressed Reload in the prompt. */
    requestReload() {
      if (reloaded) return
      if (activated) reload()
      else request()
    },
    /** Visibility or the timers changed. */
    check,
    /** An update is still waiting for this tab to act on it. */
    get pending() {
      return (pending || activated) && !requested && !reloaded
    },
  }
}
