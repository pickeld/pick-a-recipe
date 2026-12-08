import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Pause, Play, Plus, Timer, X } from 'lucide-react'
import { toast } from 'sonner'

import { formatClock } from '@/lib/kitchen-format'
import type { StepTimer } from '@/lib/kitchen'
import { isPageVisible } from '@/lib/platform'
import { addTime, beep, remaining, removeTimer, togglePause, useTimers, watchTimers, type KitchenTimer } from '@/lib/timer-store'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import { startStepTimer, useStepTimerLabel } from '@/components/kitchen/timer-label'

/** Runs a timer command and says so when it could not reach the timer's owner. */
function useTimerCommand() {
  const { t } = useTranslation()
  return (command: () => unknown) => {
    try {
      command()
    } catch {
      toast.error(t('timers.failed'))
    }
  }
}

/** `prominent` is the chip as a start button ("Start timer: 10 min"), for the step the cook is on. */
export function TimerChip({ timer, recipe, className, prominent = false }: { timer: StepTimer; recipe: string; className?: string; prominent?: boolean }) {
  const { t } = useTranslation()
  const run = useTimerCommand()
  const label = useStepTimerLabel()(timer)
  return (
    <button
      type="button"
      onClick={() => run(() => startStepTimer(timer, label, recipe))}
      className={cn(
        'inline-flex items-center gap-1 rounded-full border border-primary/30 bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary hover:bg-primary/20',
        prominent && 'border-primary bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90',
        className,
      )}
      title={t('timers.start')}
    >
      {prominent ? <Play className="size-3.5" /> : <Timer className="size-3.5" />}
      {prominent ? t('timers.startFor', { label }) : label}
    </button>
  )
}

/** True only when a system notification was really shown: Android Chrome throws "Illegal constructor" even with permission. */
function notify(title: string, body: string): boolean {
  if (isPageVisible() || !('Notification' in window) || Notification.permission !== 'granted') return false
  try {
    new Notification(title, { body })
    return true
  } catch {
    return false
  }
}

/** The app's one completion and failure alert for kitchen timers; mounted once, next to the Toaster. */
export function TimerAlerts() {
  const { t } = useTranslation()

  useEffect(
    () =>
      watchTimers(
        (timer) => {
          beep()
          const title = t('timers.done', { label: timer.label })
          if (!notify(title, timer.recipe)) toast.success(title, { description: timer.recipe, duration: 15000 })
        },
        (error) => toast.error(t(error.code === 'syncFailed' ? 'timers.syncFailed' : 'timers.failed')),
      ),
    [t],
  )
  return null
}

/**
 * Where focus goes when the tray has no timer left to focus: the page's h1, wherever it is (cook
 * mode's sits in a header outside <main>), else main's first h2. Never <main> itself, which a
 * screen reader would read out whole.
 */
// The bare 'h1' is the screen's own h1 (cook mode keeps it in <header>, outside <main>); route dialogs
// portal after main, so nothing else comes first. Never <main> itself: TalkBack reads all of it.
function focusPage() {
  const target = ['main h1', 'h1', 'main h2'].map((q) => document.querySelector<HTMLElement>(q)).find(Boolean)
  if (!target) return
  if (!target.hasAttribute('tabindex')) target.tabIndex = -1
  target.focus({ preventScroll: true })
}

/**
 * Running timers, pinned to the bottom of the screen on every page. `inline` puts them in the page flow
 * instead, for a page with its own bottom bar (cook mode), so they take room above it rather than cover it.
 */
export function TimerTray({ inline = false }: { inline?: boolean }) {
  const { t } = useTranslation()
  const { timers } = useTimers()
  const run = useTimerCommand()
  const tray = useRef<HTMLDivElement>(null)
  // A dismissed timer leaves once its owner (maybe the app) says so; focus moves on when it has gone.
  const refocus = useRef<{ gone: string; next: string | null } | null>(null)

  useEffect(() => {
    const want = refocus.current
    if (!want || timers.some((x) => x.id === want.gone)) return
    refocus.current = null
    const next = want.next && tray.current?.querySelector<HTMLElement>(`[data-timer-id="${CSS.escape(want.next)}"] [data-dismiss]`)
    if (next) next.focus()
    else focusPage()
  }, [timers])

  const dismiss = (id: string) => {
    const at = timers.findIndex((x) => x.id === id)
    const next = timers[at + 1] ?? timers[at - 1]
    refocus.current = { gone: id, next: next?.id ?? null }
    run(() => removeTimer(id))
  }

  const spokenLeft = (timer: KitchenTimer) => {
    if (timer.done) return t('timers.finished')
    const left = remaining(timer)
    return left < 60 ? t('timers.underMinute') : t('timers.minutesLeft', { count: Math.ceil(left / 60) })
  }

  if (!timers.length) return null
  return (
    <div
      ref={tray}
      data-timer-tray
      className={cn(
        'no-print flex flex-wrap justify-center gap-2',
        inline
          ? 'shrink-0 px-4 py-2'
          : 'fixed bottom-[calc(1rem+var(--inset-bottom))] start-1/2 z-40 max-w-[calc(100vw-2rem)] -translate-x-1/2 rtl:translate-x-1/2',
      )}
    >
      {timers.map((timer) => (
        <div
          key={timer.id}
          data-timer-id={timer.id}
          className={cn(
            'flex items-center gap-2 rounded-full border bg-popover py-1 ps-3 pe-1 shadow-lg',
            timer.done && 'animate-pulse border-primary bg-primary text-primary-foreground',
          )}
        >
          <span className="max-w-40 truncate text-sm" dir="auto">{timer.label}</span>
          {/* TalkBack reads a focused clock on every tick, so it hears a text that changes once a minute. */}
          <span className="font-mono text-sm tabular-nums" aria-hidden="true">{formatClock(remaining(timer))}</span>
          <span className="sr-only">{spokenLeft(timer)}</span>
          {!timer.done && (
            <Button size="icon-xs" variant="ghost" onClick={() => run(() => togglePause(timer.id))} aria-label={timer.pausedLeft === null ? t('timers.pause') : t('timers.resume')}>
              {timer.pausedLeft === null ? <Pause /> : <Play />}
            </Button>
          )}
          <Button size="icon-xs" variant="ghost" onClick={() => run(() => addTime(timer.id, 60))} aria-label={t('timers.addMinute')}>
            <Plus />
          </Button>
          <Button size="icon-xs" variant="ghost" onClick={() => dismiss(timer.id)} aria-label={t('timers.dismiss')} data-dismiss>
            <X />
          </Button>
        </div>
      ))}
    </div>
  )
}
