package com.pickel.pickarecipe.timers

import com.pickel.pickarecipe.timers.TimerAction.HideCountdown
import com.pickel.pickarecipe.timers.TimerAction.Ring
import com.pickel.pickarecipe.timers.TimerAction.Schedule
import com.pickel.pickarecipe.timers.TimerAction.ShowCountdown
import com.pickel.pickarecipe.timers.TimerAction.Silence
import com.pickel.pickarecipe.timers.TimerAction.Unschedule
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class TimerPlanTest {
    private val none = TimerState()
    private val running = none.start(KitchenTimer("t1", "Pasta", "Carbonara", endsAt = 61_000, duration = 60.0))
    private val timer get() = running.timers.single()

    @Test
    fun exactAlarmsOnlyWithTheGrantFromApi31() {
        assertEquals(AlarmMode.EXACT, alarmMode(sdk = 30, canScheduleExact = false))
        assertEquals(AlarmMode.EXACT, alarmMode(sdk = 34, canScheduleExact = true))
        assertEquals(AlarmMode.WINDOW, alarmMode(sdk = 34, canScheduleExact = false))
    }

    @Test
    fun anExactAlarmNeedsNoCountdown() {
        assertEquals(listOf(Schedule(timer, AlarmMode.EXACT), HideCountdown("t1")), planTimers(none, running, AlarmMode.EXACT))
    }

    @Test
    fun aWindowAlarmShowsTheCountdown() {
        assertEquals(listOf(Schedule(timer, AlarmMode.WINDOW), ShowCountdown(timer)), planTimers(none, running, AlarmMode.WINDOW))
    }

    @Test
    fun pauseUnschedulesAndHidesTheCountdown() {
        val paused = running.toggle("t1", 31_000)
        assertEquals(listOf(Unschedule("t1"), HideCountdown("t1")), planTimers(running, paused, AlarmMode.WINDOW))
    }

    @Test
    fun aTimerRingsOnceWhenItBecomesDone() {
        val done = running.finishDue(61_000)
        val first = planTimers(running, done, AlarmMode.EXACT)
        assertTrue(Ring(done.timers.single()) in first)
        // A new process reconciling the same list rings nothing again.
        assertTrue(planTimers(done, done, AlarmMode.EXACT).none { it is Ring })
    }

    @Test
    fun addingTimeToADoneTimerSilencesItAndSchedulesAgain() {
        val done = running.finishDue(61_000)
        val again = done.add("t1", 30_000, now = 70_000)
        assertEquals(
            listOf(Schedule(again.timers.single(), AlarmMode.EXACT), HideCountdown("t1"), Silence("t1")),
            planTimers(done, again, AlarmMode.EXACT),
        )
    }

    @Test
    fun aRemovedTimerLeavesNothingBehind() {
        assertEquals(listOf(Unschedule("t1"), HideCountdown("t1"), Silence("t1")), planTimers(running, running.remove("t1"), AlarmMode.EXACT))
    }

    @Test
    fun reconcilingReschedulesEveryRunningTimer() {
        assertEquals(listOf(Schedule(timer, AlarmMode.EXACT), HideCountdown("t1")), planTimers(running, running, AlarmMode.EXACT))
    }
}
