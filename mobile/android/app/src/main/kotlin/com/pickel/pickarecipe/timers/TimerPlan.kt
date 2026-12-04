package com.pickel.pickarecipe.timers

import android.os.Build

/** How a running timer's alarm rings. */
enum class AlarmMode {
    /** `setExactAndAllowWhileIdle`: on time, even in Doze. Needs `SCHEDULE_EXACT_ALARM` from API 31. */
    EXACT,

    /**
     * No `SCHEDULE_EXACT_ALARM` grant: [TimerService] keeps the process awake and rings on time.
     * A `setWindow` alarm and the countdown notifications stay as the fallback, for when the
     * service cannot start or the process dies. With a Live Update the soonest timer's countdown
     * comes back on the Live Update guard ([TimerAlarms.guardLive]) after a process death.
     */
    WINDOW,
}

/** Never `USE_EXACT_ALARM`: without the user's `SCHEDULE_EXACT_ALARM` grant, timers use [AlarmMode.WINDOW]. */
fun alarmMode(sdk: Int, canScheduleExact: Boolean): AlarmMode =
    if (sdk < Build.VERSION_CODES.S || canScheduleExact) AlarmMode.EXACT else AlarmMode.WINDOW

/** The foreground service runs only while a timer counts down without an exact alarm. */
fun timerServiceNeeded(state: TimerState, mode: AlarmMode): Boolean =
    mode == AlarmMode.WINDOW && state.timers.any { it.running }

/** Margin after the next end, so the wake lock outlasts the ring that ends it. */
const val WAKE_GRACE_MS = 60_000L

/** How long the service holds its wake lock: until the next running timer ends, plus [WAKE_GRACE_MS]. */
fun wakeLockMillis(state: TimerState, now: Long): Long {
    val next = state.timers.filter { it.running }.minOfOrNull { it.endsAt } ?: return WAKE_GRACE_MS
    return (next - now).coerceAtLeast(0L) + WAKE_GRACE_MS
}

/** The running timer that ends first: what the service's notification counts down to. */
fun soonest(state: TimerState): KitchenTimer? = state.timers.filter { it.running }.minByOrNull { it.endsAt }

/**
 * What the service's notification says. With one running timer it reads like that timer's own
 * countdown (label, then recipe), since Android shows a lone group child in the summary's place;
 * with more, it counts them and names the one that ends first.
 */
sealed interface ServiceSummary {
    data object Idle : ServiceSummary
    data class One(val timer: KitchenTimer) : ServiceSummary
    data class Many(val count: Int, val next: KitchenTimer) : ServiceSummary
}

fun serviceSummary(state: TimerState): ServiceSummary {
    val running = state.timers.filter { it.running }
    val next = running.minByOrNull { it.endsAt } ?: return ServiceSummary.Idle
    return if (running.size == 1) ServiceSummary.One(next) else ServiceSummary.Many(running.size, next)
}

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
