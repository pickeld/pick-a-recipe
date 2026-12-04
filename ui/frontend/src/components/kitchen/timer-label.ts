import { useTranslation } from 'react-i18next'

import type { StepTimer } from '@/lib/kitchen'
import { startTimer } from '@/lib/timer-store'
import { useMinutesLabel } from '@/components/kitchen/bits'

/** A step timer's chip text, in the interface language. */
export function useStepTimerLabel() {
  const { t } = useTranslation()
  const minutes = useMinutesLabel()
  return (timer: StepTimer) => timer.max_seconds
    ? `${minutes(Math.round(timer.seconds / 60))}–${minutes(Math.round(timer.max_seconds / 60))}`
    : timer.seconds < 60 ? t('time.s', { count: timer.seconds }) : minutes(Math.round(timer.seconds / 60))
}

/**
 * Starts a step timer the way its chip does; voice commands use it too. Throws a TimerError.
 * [label] is the chip's text, in the interface language: the tray and the app's notifications show it.
 * The step's own match (`timer.label`, "3 minutes" in an English recipe) is only a fallback.
 */
export function startStepTimer(timer: StepTimer, label: string, recipe: string) {
  return startTimer(timer.max_seconds ?? timer.seconds, label || timer.label, recipe)
}
