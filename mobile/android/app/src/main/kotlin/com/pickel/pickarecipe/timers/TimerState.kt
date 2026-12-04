package com.pickel.pickarecipe.timers

import kotlinx.serialization.Serializable
import kotlin.math.max

/**
 * P2-7: one kitchen timer as the native store keeps it. The wire fields follow `timersChanged`
 * in contracts/bridge-contract.json: `endsAt` epoch ms, `duration` seconds, `pausedLeft` ms
 * while paused. [openPath] and [server] stay native: where a tap on its notification goes, as
 * does [lengthMs]: the whole run in ms, "+1 min" included, for the Live Update's bar ([length]).
 */
@Serializable
data class KitchenTimer(
    val id: String,
    val label: String,
    val recipe: String,
    val endsAt: Long,
    val duration: Double,
    val pausedLeft: Long? = null,
    val done: Boolean = false,
    val openPath: String = "/",
    val server: String = "",
    val lengthMs: Long? = null,
) {
    /** The whole run: [duration] until time is added, then that plus every addition. */
    val length: Long get() = lengthMs ?: (duration * 1000).toLong()

    val running: Boolean get() = !done && pausedLeft == null

    fun dueAt(now: Long): Boolean = running && endsAt <= now
}

/**
 * Every timer and the revision of this list. Each change bumps [revision] by one, and an
 * operation that changes nothing returns the same state, so nothing is broadcast for it.
 * The rules mirror the web clock in `ui/frontend/src/lib/timer-backend.ts`.
 */
@Serializable
data class TimerState(val revision: Long = 0, val timers: List<KitchenTimer> = emptyList()) {
    /** A repeated id is ignored: the web never retries a start, so a second one is not a new timer. */
    fun start(timer: KitchenTimer): TimerState =
        if (timers.any { it.id == timer.id } || timers.size >= MAX_TIMERS) this else next(timers + timer)

    fun toggle(id: String, now: Long): TimerState = change(id) { t ->
        when {
            t.done -> t
            t.pausedLeft == null -> t.copy(pausedLeft = max(0L, t.endsAt - now))
            else -> t.copy(endsAt = now + t.pausedLeft, pausedLeft = null)
        }
    }

    fun add(id: String, millis: Long, now: Long): TimerState = change(id) { t ->
        when {
            t.done -> t.copy(done = false, endsAt = now + millis, pausedLeft = null, lengthMs = millis)
            t.pausedLeft != null -> t.copy(pausedLeft = t.pausedLeft + millis, lengthMs = t.length + millis)
            else -> t.copy(endsAt = t.endsAt + millis, lengthMs = t.length + millis)
        }
    }

    /**
     * Gives [KitchenTimer.lengthMs] to a timer saved before it existed whose time left is already
     * longer than its [KitchenTimer.duration]: "+1 min" then moved only `endsAt`, so the duration
     * is shorter than the run and the bar would sit at 0 elapsed. What has run since the add is
     * unknown, so the run is taken as the time left now: the bar starts empty once and then fills,
     * with no second reset when the time left drops under the duration. Not a change (the field is
     * native and off the wire), so the revision stays.
     */
    fun withLegacyLengths(now: Long): TimerState {
        if (timers.none { legacyLength(it, now) != null }) return this
        return copy(timers = timers.map { t -> legacyLength(t, now)?.let { t.copy(lengthMs = it) } ?: t })
    }

    private fun legacyLength(t: KitchenTimer, now: Long): Long? {
        if (t.lengthMs != null || t.done) return null
        val left = t.pausedLeft ?: (t.endsAt - now)
        return left.takeIf { it > t.length }
    }

    fun remove(id: String): TimerState = if (timers.none { it.id == id }) this else next(timers.filter { it.id != id })

    /** Every running timer whose end has passed is done. */
    fun finishDue(now: Long): TimerState =
        if (timers.none { it.dueAt(now) }) this else next(timers.map { if (it.dueAt(now)) it.copy(done = true) else it })

    private fun change(id: String, edit: (KitchenTimer) -> KitchenTimer): TimerState {
        val index = timers.indexOfFirst { it.id == id }
        if (index < 0) return this
        val changed = edit(timers[index])
        if (changed == timers[index]) return this
        return next(timers.toMutableList().also { it[index] = changed })
    }

    private fun next(list: List<KitchenTimer>) = TimerState(revision + 1, list)

    companion object {
        /** More than any kitchen needs; each timer holds an alarm. */
        const val MAX_TIMERS = 50
    }
}
