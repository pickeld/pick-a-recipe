package com.pickel.pickarecipe.timers

import com.pickel.pickarecipe.timers.TimerAction.HideCountdown
import com.pickel.pickarecipe.timers.TimerAction.Schedule
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** When [TimerService] runs, how long it keeps the CPU awake, and the move to exact alarms. */
class TimerServiceTest {
    private val none = TimerState()
    private val pasta = KitchenTimer("t1", "Pasta", "Carbonara", endsAt = 61_000, duration = 60.0)
    private val sauce = KitchenTimer("t2", "Sauce", "Carbonara", endsAt = 301_000, duration = 300.0)
    private val one = none.start(pasta)
    private val two = one.start(sauce)

    @Test
    fun startsWhenATimerRunsWithoutTheGrant() {
        assertTrue(timerServiceNeeded(one, AlarmMode.WINDOW))
        assertTrue(timerServiceNeeded(two, AlarmMode.WINDOW))
    }

    @Test
    fun neverRunsWithExactAlarms() {
        assertFalse(timerServiceNeeded(one, AlarmMode.EXACT))
        assertFalse(timerServiceNeeded(none, AlarmMode.EXACT))
    }

    @Test
    fun stopsWhenNoTimerIsLeft() {
        assertFalse(timerServiceNeeded(none, AlarmMode.WINDOW))
        assertFalse(timerServiceNeeded(one.remove("t1"), AlarmMode.WINDOW))
    }

    @Test
    fun stopsWhenEveryTimerIsPausedOrDone() {
        assertFalse(timerServiceNeeded(one.toggle("t1", 31_000), AlarmMode.WINDOW))
        assertFalse(timerServiceNeeded(one.finishDue(61_000), AlarmMode.WINDOW))
        // A timer that resumes or gets more time runs it again.
        assertTrue(timerServiceNeeded(one.toggle("t1", 31_000).toggle("t1", 40_000), AlarmMode.WINDOW))
        assertTrue(timerServiceNeeded(one.finishDue(61_000).add("t1", 30_000, 70_000), AlarmMode.WINDOW))
    }

    @Test
    fun keepsRunningWhileAnotherTimerStillCountsDown() {
        val firstRang = two.finishDue(61_000)
        assertTrue(timerServiceNeeded(firstRang, AlarmMode.WINDOW))
        assertEquals("t2", soonest(firstRang)?.id)
        assertFalse(timerServiceNeeded(firstRang.finishDue(301_000), AlarmMode.WINDOW))
    }

    @Test
    fun theGrantMovesRunningTimersToExactAlarmsAndStopsTheService() {
        // The grant's broadcast or the next resume reconciles the same list in the new mode.
        val plan = planTimers(two, two, AlarmMode.EXACT)
        assertEquals(
            listOf(Schedule(pasta, AlarmMode.EXACT), HideCountdown("t1"), Schedule(sauce, AlarmMode.EXACT), HideCountdown("t2")),
            plan,
        )
        assertFalse(timerServiceNeeded(two, AlarmMode.EXACT))
    }

    @Test
    fun theWakeLockLastsUntilTheNextEndPlusAMargin() {
        assertEquals(60_000 + WAKE_GRACE_MS, wakeLockMillis(two, now = 1_000))
        assertEquals(240_000 + WAKE_GRACE_MS, wakeLockMillis(two.finishDue(61_000), now = 61_000))
        // Overdue (the tick is about to finish it) or nothing running: only the margin.
        assertEquals(WAKE_GRACE_MS, wakeLockMillis(one, now = 90_000))
        assertEquals(WAKE_GRACE_MS, wakeLockMillis(none, now = 0))
    }

    @Test
    fun theNotificationCountsDownToTheSoonestRunningTimer() {
        assertEquals(pasta, soonest(two))
        assertEquals(sauce, soonest(two.toggle("t1", 10_000)))
        assertNull(soonest(none))
    }

    @Test
    fun theExplanationShowsOnceAndOnlyWithoutTheGrant() {
        assertTrue(ExactAlarmPrompt.shouldExplain(AlarmMode.WINDOW, explained = false))
        assertFalse(ExactAlarmPrompt.shouldExplain(AlarmMode.WINDOW, explained = true))
        assertFalse(ExactAlarmPrompt.shouldExplain(AlarmMode.EXACT, explained = false))
    }
}
