package com.pickel.pickarecipe.timers

import android.os.Build
import kotlin.math.max

/**
 * Android 16 Live Updates for the kitchen timers: on API 36.1+, while the user lets the app post
 * promoted notifications, [TimerService]'s notification stops being the countdowns' group summary
 * (a summary can't be promoted) and asks to be promoted, with a progress bar for the timer that
 * ends first ([soonest]). Below that, and whenever the user turns promotion off, it stays the
 * group summary it always was. Rings never change.
 */

/** `Build.VERSION_CODES_FULL.BAKLAVA_1`: the first release with `setRequestPromotedOngoing`. */
const val LIVE_UPDATE_SDK_FULL = 3_600_001

/** [sdkIntFull] is `Build.VERSION.SDK_INT_FULL`, which exists only from API 36. */
fun liveUpdateSdk(sdkInt: Int, sdkIntFull: Int): Boolean =
    sdkInt >= Build.VERSION_CODES.BAKLAVA && sdkIntFull >= LIVE_UPDATE_SDK_FULL

/** The promoted notification's bar, in whole seconds as `ProgressStyle` takes them. */
data class LiveProgress(val total: Int, val elapsed: Int)

/**
 * The bar spans the whole run, [KitchenTimer.length], so "+1 min" lengthens it and keeps what has
 * already run; elapsed is what is left subtracted from it. Never shorter than what is left (a
 * clock change), nor than a second.
 */
fun liveProgress(timer: KitchenTimer, now: Long): LiveProgress {
    val left = max(0L, timer.endsAt - now)
    val total = max(max(timer.length, left), 1000L)
    return LiveProgress((total / 1000).toInt(), ((total - left) / 1000).toInt())
}

/** The status-bar chip's short text; null lets the chip run the chronometer instead. */
sealed interface LiveChip {
    data class Minutes(val count: Int) : LiveChip
    data class Hours(val count: Int) : LiveChip
}

private const val MINUTE_MS = 60_000L
private const val HOUR_MS = 3_600_000L

/**
 * Minutes left, rounded up ("5 min"), or hours past 99 minutes so it stays within the chip's
 * 7 characters. The last minute has no text: the chip's chronometer counts its seconds.
 */
fun liveChip(leftMs: Long): LiveChip? = when {
    leftMs < MINUTE_MS -> null
    leftMs <= 99 * MINUTE_MS -> LiveChip.Minutes(((leftMs + MINUTE_MS - 1) / MINUTE_MS).toInt())
    else -> LiveChip.Hours(((leftMs + HOUR_MS - 1) / HOUR_MS).toInt())
}

/** Past the boundary, so a tick that fires a little early still sees the new minute. */
private const val TICK_MARGIN_MS = 250L

/**
 * A promoted notification's bar and text move only when it is posted again: the delay until the
 * minutes left next change, or null in the last minute, which the chronometer covers. At most
 * one repost a minute, well under the system's rate limit.
 */
fun liveRefreshDelay(leftMs: Long): Long? {
    if (leftMs < MINUTE_MS) return null
    return leftMs - (leftMs - 1) / MINUTE_MS * MINUTE_MS + TICK_MARGIN_MS
}

/**
 * How far ahead [TimerService] moves its Live Update guard on each repost: past the longest
 * [liveRefreshDelay], with room for an inexact alarm, so it fires only once the reposts stop.
 */
const val LIVE_GUARD_MS = 150_000L

/**
 * While promotion is off the service posts nothing on a timer, so it looks this often whether
 * the user turned it back on, and plans the Live Update again. The service runs only with its
 * wake lock held ([AlarmMode.WINDOW]), so the check wakes nothing; it is one binder call.
 */
const val LIVE_PROBE_MS = 15_000L

/**
 * When [TimerService] looks again: at the next minute change while it is a Live Update
 * ([liveRefreshDelay]), every [LIVE_PROBE_MS] while promotion is off on a device that has it,
 * never below API 36.1.
 */
fun liveNextCheck(supported: Boolean, live: Boolean, leftMs: Long): Long? = when {
    live -> liveRefreshDelay(leftMs)
    supported -> LIVE_PROBE_MS
    else -> null
}

/** Whether countdowns planned for [applied] (null: not planned yet) need planning again for [live]. */
fun livePlanStale(applied: Boolean?, live: Boolean): Boolean = applied != live

/**
 * The timer the Live Update shows has no countdown of its own, so it is not listed twice. The
 * service posts it back if it cannot go foreground.
 */
fun withoutLiveCountdown(actions: List<TimerAction>, liveId: String?): List<TimerAction> =
    if (liveId == null) {
        actions
    } else {
        actions.map { if (it is TimerAction.ShowCountdown && it.timer.id == liveId) TimerAction.HideCountdown(liveId) else it }
    }
