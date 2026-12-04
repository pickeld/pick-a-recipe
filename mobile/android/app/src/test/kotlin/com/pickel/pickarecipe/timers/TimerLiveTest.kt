package com.pickel.pickarecipe.timers

import com.pickel.pickarecipe.timers.TimerAction.HideCountdown
import com.pickel.pickarecipe.timers.TimerAction.Schedule
import com.pickel.pickarecipe.timers.TimerAction.ShowCountdown
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TimerLiveTest {
    private val pasta = KitchenTimer("t1", "Pasta", "", endsAt = 600_000, duration = 600.0)
    private val eggs = KitchenTimer("t2", "Eggs", "", endsAt = 300_000, duration = 300.0)

    @Test
    fun liveUpdatesNeedApi36Point1() {
        assertFalse(liveUpdateSdk(35, 3_500_000))
        assertFalse(liveUpdateSdk(36, 3_600_000))
        assertTrue(liveUpdateSdk(36, 3_600_001))
        assertTrue(liveUpdateSdk(37, 3_700_000))
        assertEquals(android.os.Build.VERSION_CODES_FULL.BAKLAVA_1, LIVE_UPDATE_SDK_FULL)
    }

    @Test
    fun theBarFillsAsTheTimerRuns() {
        assertEquals(LiveProgress(600, 0), liveProgress(pasta, now = 0))
        assertEquals(LiveProgress(600, 240), liveProgress(pasta, now = 240_000))
        assertEquals(LiveProgress(600, 600), liveProgress(pasta, now = 700_000))
    }

    @Test
    fun aMinuteAddedLengthensTheBarAndKeepsWhatHasRun() {
        // QA: a 2 min timer with 98 s left showed 0/158, then 0/120 a little later.
        val two = KitchenTimer("t3", "Rice", "", endsAt = 120_000, duration = 120.0)
        val added = TimerState().start(two).add("t3", 60_000, now = 22_000).timers.single()
        assertEquals(LiveProgress(180, 22), liveProgress(added, now = 22_000))
        assertEquals(LiveProgress(180, 60), liveProgress(added, now = 60_000))
        assertEquals(LiveProgress(180, 180), liveProgress(added, now = 180_000))
    }

    @Test
    fun everyAdditionCountsEvenWhilePaused() {
        val state = TimerState().start(pasta).add("t1", 60_000, now = 100_000)
        val paused = state.toggle("t1", now = 160_000).add("t1", 60_000, now = 170_000)
        val resumed = paused.toggle("t1", now = 200_000).timers.single()
        assertEquals(720_000L, resumed.length)
        assertEquals(LiveProgress(720, 160), liveProgress(resumed, now = 200_000))
    }

    @Test
    fun aRestartedTimerIsAsLongAsWhatWasAdded() {
        val done = TimerState().start(pasta).add("t1", 60_000, now = 0).finishDue(700_000)
        val again = done.add("t1", 30_000, now = 710_000).timers.single()
        assertEquals(LiveProgress(30, 0), liveProgress(again, now = 710_000))
    }

    @Test
    fun aStoredTimerWithoutALengthUsesItsDuration() {
        val stored = kotlinx.serialization.json.Json { ignoreUnknownKeys = true }.decodeFromString(KitchenTimer.serializer(), """{"id":"t1","label":"P","recipe":"","endsAt":1,"duration":90.5}""")
        assertEquals(90_500L, stored.length)
    }

    @Test
    fun theChipRoundsMinutesUpAndLeavesTheLastMinuteToTheChronometer() {
        assertNull(liveChip(59_999))
        assertEquals(LiveChip.Minutes(1), liveChip(60_000))
        assertEquals(LiveChip.Minutes(5), liveChip(240_001))
        assertEquals(LiveChip.Minutes(99), liveChip(99 * 60_000L))
        assertEquals(LiveChip.Hours(2), liveChip(99 * 60_000L + 1))
    }

    @Test
    fun repostsWhenTheMinutesLeftChange() {
        assertEquals(60_250L, liveRefreshDelay(300_000))
        assertEquals(1_250L, liveRefreshDelay(241_000))
        assertNull(liveRefreshDelay(59_999))
        val left = 241_000L - liveRefreshDelay(241_000)!!
        assertEquals(LiveChip.Minutes(4), liveChip(left))
    }

    @Test
    fun theSoonestTimerIsTheLiveOne() {
        assertEquals(eggs, soonest(TimerState().start(pasta).start(eggs)))
    }

    @Test
    fun theLiveTimerHasNoCountdownOfItsOwn() {
        val actions = listOf(Schedule(eggs, AlarmMode.WINDOW), ShowCountdown(eggs), ShowCountdown(pasta))
        assertEquals(listOf(Schedule(eggs, AlarmMode.WINDOW), HideCountdown("t2"), ShowCountdown(pasta)), withoutLiveCountdown(actions, "t2"))
        assertEquals(actions, withoutLiveCountdown(actions, null))
    }

    @Test
    fun turningPromotionOffPlansTheCountdownsAgain() {
        assertTrue(livePlanStale(applied = true, live = false))
        assertTrue(livePlanStale(applied = false, live = true))
        assertTrue(livePlanStale(applied = null, live = false))
        assertFalse(livePlanStale(applied = true, live = true))
    }

    @Test
    fun withPromotionOffTheServiceLooksAgainSoon() {
        assertEquals(liveRefreshDelay(300_000), liveNextCheck(supported = true, live = true, leftMs = 300_000))
        assertNull(liveNextCheck(supported = true, live = true, leftMs = 30_000))
        assertEquals(LIVE_PROBE_MS, liveNextCheck(supported = true, live = false, leftMs = 30_000))
        assertNull(liveNextCheck(supported = false, live = false, leftMs = 300_000))
        assertTrue(LIVE_PROBE_MS < 65_000)
    }

    @Test
    fun theGuardOutlastsEveryRepost() {
        val longest = (60_000L..120_000L step 1_000).maxOf { liveRefreshDelay(it)!! }
        assertTrue(LIVE_GUARD_MS > 2 * longest)
    }
}
