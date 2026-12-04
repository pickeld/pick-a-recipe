package com.pickel.pickarecipe.widget

import com.pickel.pickarecipe.timers.KitchenTimer
import com.pickel.pickarecipe.timers.TimerState
import org.junit.Assert.assertEquals
import org.junit.Test

class TimerWidgetStateTest {
    private val now = 1_000_000L

    private fun timer(id: String, endsAt: Long, label: String = id, pausedLeft: Long? = null, done: Boolean = false) =
        KitchenTimer(id, label, recipe = "Soup", endsAt = endsAt, duration = 60.0, pausedLeft = pausedLeft, done = done)

    @Test
    fun noTimersIsTheEmptyState() {
        assertEquals(TimerWidgetState(emptyList(), 0), timerWidgetState(TimerState(), now))
    }

    @Test
    fun finishedFirstThenRunningByEndThenPausedByTimeLeft() {
        val state = TimerState(
            1,
            listOf(
                timer("paused", now + 99_000, pausedLeft = 30_000),
                timer("late", now + 60_000),
                timer("soon", now + 10_000),
                timer("over", now - 1), // its end passed before the store finished it
            ),
        )
        val shown = timerWidgetState(state, now)
        assertEquals(listOf("over", "soon", "late"), shown.rows.map { it.id })
        assertEquals(listOf(TimerStatus.Done, TimerStatus.Running(now + 10_000), TimerStatus.Running(now + 60_000)), shown.rows.map { it.status })
        assertEquals(1, shown.more)
    }

    @Test
    fun pausedKeepsItsTimeLeftAndABlankLabelFallsBackToTheRecipe() {
        val shown = timerWidgetState(TimerState(1, listOf(timer("a", now, label = " ", pausedLeft = 42_000), timer("b", 0, done = true))), now)
        assertEquals(listOf(TimerStatus.Done, TimerStatus.Paused(42_000)), shown.rows.map { it.status })
        assertEquals("Soup", shown.rows[1].label)
    }
}
