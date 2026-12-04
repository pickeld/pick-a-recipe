package com.pickel.pickarecipe.widget

import com.pickel.pickarecipe.timers.KitchenTimer
import com.pickel.pickarecipe.timers.TimerState
import kotlin.math.max

/** How a row counts: down to [endsAt] (epoch ms), held at [leftMillis], or finished and ringing. */
sealed interface TimerStatus {
    data class Running(val endsAt: Long) : TimerStatus

    data class Paused(val leftMillis: Long) : TimerStatus

    data object Done : TimerStatus
}

/** [label] is empty for a timer without a label or recipe name; the widget names it then. [timer] is for its tap. */
data class TimerRow(val id: String, val label: String, val status: TimerStatus, val timer: KitchenTimer)

/** Empty [rows] is the "No timers running" state; [more] counts the timers left out. */
data class TimerWidgetState(val rows: List<TimerRow>, val more: Int)

/** At most this many rows: each one is a countdown and two buttons. */
internal const val MAX_TIMER_ROWS = 3

/**
 * The kitchen timers as the widget shows them at [now]: finished ones first (they ring until
 * stopped), then running ones by end, then paused ones by time left. A running timer whose end
 * has passed counts as finished, even before the store has finished it.
 */
fun timerWidgetState(state: TimerState, now: Long): TimerWidgetState {
    val rows = state.timers.map { timer ->
        val status = when {
            timer.done || timer.dueAt(now) -> TimerStatus.Done
            timer.pausedLeft != null -> TimerStatus.Paused(max(0L, timer.pausedLeft))
            else -> TimerStatus.Running(timer.endsAt)
        }
        TimerRow(timer.id, timer.label.ifBlank { timer.recipe }.trim(), status, timer)
    }.sortedWith(
        compareBy<TimerRow> { row ->
            when (row.status) {
                TimerStatus.Done -> 0
                is TimerStatus.Running -> 1
                is TimerStatus.Paused -> 2
            }
        }.thenBy { row ->
            when (val status = row.status) {
                TimerStatus.Done -> 0L
                is TimerStatus.Running -> status.endsAt
                is TimerStatus.Paused -> status.leftMillis
            }
        },
    )
    return TimerWidgetState(rows.take(MAX_TIMER_ROWS), max(0, rows.size - MAX_TIMER_ROWS))
}
