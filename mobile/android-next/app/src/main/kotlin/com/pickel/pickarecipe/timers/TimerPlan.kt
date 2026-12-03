package com.pickel.pickarecipe.timers

import android.os.Build

/** How a running timer's alarm rings. */
enum class AlarmMode {
    /** `setExactAndAllowWhileIdle`: on time, even in Doze. Needs `SCHEDULE_EXACT_ALARM` from API 31. */
    EXACT,

    /** `setWindow` and an ongoing countdown notification, so the time left shows even if the ring is late. */
    WINDOW,
}

/** Never `USE_EXACT_ALARM`: without the user's `SCHEDULE_EXACT_ALARM` grant, timers use [AlarmMode.WINDOW]. */
fun alarmMode(sdk: Int, canScheduleExact: Boolean): AlarmMode =
    if (sdk < Build.VERSION_CODES.S || canScheduleExact) AlarmMode.EXACT else AlarmMode.WINDOW

/** One step that brings the alarms and notifications in line with the store. */
sealed interface TimerAction {
    data class Schedule(val timer: KitchenTimer, val mode: AlarmMode) : TimerAction
    data class Unschedule(val id: String) : TimerAction
    data class ShowCountdown(val timer: KitchenTimer) : TimerAction
    data class HideCountdown(val id: String) : TimerAction
    data class Ring(val timer: KitchenTimer) : TimerAction
    data class Silence(val id: String) : TimerAction
}

/** The steps for one store update: none unless the change was saved. */
fun planUpdate(update: TimerUpdate, mode: AlarmMode): List<TimerAction> =
    if (update is TimerUpdate.Changed) planTimers(update.before, update.after, mode) else emptyList()

/**
 * The steps from [old] to [new]. Running timers are always (re)scheduled, so the plan also
 * restores alarms in a new process; only a timer that becomes done here rings, so one never
 * rings twice.
 */
fun planTimers(old: TimerState, new: TimerState, mode: AlarmMode): List<TimerAction> {
    val before = old.timers.associateBy { it.id }
    val actions = mutableListOf<TimerAction>()
    for (timer in new.timers) {
        val was = before[timer.id]
        when {
            timer.running -> {
                actions += TimerAction.Schedule(timer, mode)
                actions += if (mode == AlarmMode.WINDOW) TimerAction.ShowCountdown(timer) else TimerAction.HideCountdown(timer.id)
                if (was?.done == true) actions += TimerAction.Silence(timer.id)
            }
            else -> {
                actions += TimerAction.Unschedule(timer.id)
                actions += TimerAction.HideCountdown(timer.id)
                if (timer.done && was != null && !was.done) actions += TimerAction.Ring(timer)
            }
        }
    }
    val kept = new.timers.mapTo(HashSet()) { it.id }
    for (gone in old.timers.filter { it.id !in kept }) {
        actions += TimerAction.Unschedule(gone.id)
        actions += TimerAction.HideCountdown(gone.id)
        actions += TimerAction.Silence(gone.id)
    }
    return actions
}
