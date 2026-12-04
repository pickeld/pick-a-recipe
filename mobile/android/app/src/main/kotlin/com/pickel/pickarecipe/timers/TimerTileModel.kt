package com.pickel.pickarecipe.timers

import com.pickel.pickarecipe.widget.TimerStatus
import com.pickel.pickarecipe.widget.timerWidgetState

/** The tile's second line; the tile formats it from strings_tile.xml. */
sealed interface TileSubtitle {
    data object None : TileSubtitle

    data class Left(val minutes: Int) : TileSubtitle

    data class Paused(val minutes: Int) : TileSubtitle

    data object Done : TileSubtitle
}

/** What a tap on the tile does. */
sealed interface TileTap {
    /** No timers: timers start from a recipe step, so the tap opens the app. */
    data object Open : TileTap

    /** Pause or resume, as the widget's and the web's buttons do. */
    data class Toggle(val id: String) : TileTap

    /** A finished timer: stop it, which also silences its ring. */
    data class Stop(val id: String) : TileTap
}

/**
 * The Quick Settings tile at one moment. [label] is the timer's name, or null for the tile's own
 * name ("Kitchen timer"). [timer] is the one shown, also the long-press target. [refreshIn] is how
 * long until the minutes left change, while a timer runs; the tile redraws then if still listening.
 */
data class TileModel(
    val active: Boolean,
    val label: String?,
    val subtitle: TileSubtitle,
    val tap: TileTap,
    val timer: KitchenTimer? = null,
    val refreshIn: Long? = null,
)

/** Minutes left, rounded up, so the tile never says 0 before a timer ends. */
fun tileMinutes(leftMs: Long): Int = ((leftMs.coerceAtLeast(1L) + 59_999L) / 60_000L).toInt()

/**
 * The tile for [state] at [now]: the timer the widget lists first. A finished one comes first,
 * since it rings until stopped; then the running one that ends soonest; then the paused one with
 * the least time left. A running timer whose end has passed counts as finished.
 */
fun tileModel(state: TimerState, now: Long): TileModel {
    val row = timerWidgetState(state, now).rows.firstOrNull()
        ?: return TileModel(active = false, label = null, subtitle = TileSubtitle.None, tap = TileTap.Open)
    val label = row.label.ifEmpty { null }
    return when (val status = row.status) {
        TimerStatus.Done -> TileModel(true, label, TileSubtitle.Done, TileTap.Stop(row.id), row.timer)
        is TimerStatus.Paused -> TileModel(true, label, TileSubtitle.Paused(tileMinutes(status.leftMillis)), TileTap.Toggle(row.id), row.timer)
        is TimerStatus.Running -> {
            val left = status.endsAt - now
            // liveRefreshDelay is null in the last minute: the store's own tick finishes the timer then.
            TileModel(true, label, TileSubtitle.Left(tileMinutes(left)), TileTap.Toggle(row.id), row.timer, liveRefreshDelay(left))
        }
    }
}
