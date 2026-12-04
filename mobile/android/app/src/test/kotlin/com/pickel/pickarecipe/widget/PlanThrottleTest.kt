package com.pickel.pickarecipe.widget

import com.pickel.pickarecipe.widget.PlanThrottle.BACKGROUND_MILLIS
import com.pickel.pickarecipe.widget.PlanThrottle.FOREGROUND_MILLIS
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PlanThrottleTest {
    @Test
    fun firstForegroundRefreshes() = assertTrue(PlanThrottle.foregroundDue(null, 1_000))

    @Test
    fun foregroundWaitsFifteenMinutes() {
        assertFalse(PlanThrottle.foregroundDue(0, FOREGROUND_MILLIS - 1))
        assertTrue(PlanThrottle.foregroundDue(0, FOREGROUND_MILLIS))
    }

    @Test
    fun firstLeaveRefreshesAtOnce() = assertEquals(5_000L, PlanThrottle.backgroundRunAt(null, 5_000))

    @Test
    fun leaveAfterTheWindowRefreshesAtOnce() =
        assertEquals(BACKGROUND_MILLIS + 10, PlanThrottle.backgroundRunAt(0, BACKGROUND_MILLIS + 10))

    @Test
    fun leaveInsideTheWindowWaitsForItsEnd() = assertEquals(BACKGROUND_MILLIS, PlanThrottle.backgroundRunAt(0, 20_000))

    @Test
    fun leaveWhileOneIsWaitingJoinsIt() =
        assertEquals(BACKGROUND_MILLIS, PlanThrottle.backgroundRunAt(BACKGROUND_MILLIS, 30_000))

    @Test
    fun rapidLeavesRefreshAtMostOncePerWindow() {
        var lastRun: Long? = null
        val runs = mutableSetOf<Long>()
        for (now in 0L until 3 * BACKGROUND_MILLIS step 5_000) {
            lastRun = PlanThrottle.backgroundRunAt(lastRun, now).also { runs += it }
        }
        assertEquals(setOf(0L, BACKGROUND_MILLIS, 2 * BACKGROUND_MILLIS, 3 * BACKGROUND_MILLIS), runs)
    }
}
