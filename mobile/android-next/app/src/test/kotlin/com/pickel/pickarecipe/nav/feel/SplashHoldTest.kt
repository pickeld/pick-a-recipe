package com.pickel.pickarecipe.nav.feel

import com.pickel.pickarecipe.launch.LaunchState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SplashHoldTest {
    @Test fun notStartedDoesNotHold() {
        assertFalse(SplashHold().holding(0))
    }

    @Test fun holdsUntilTheCap() {
        val hold = SplashHold(capMs = 4_000).apply { start(1_000) }
        assertTrue(hold.holding(1_000))
        assertTrue(hold.holding(4_999))
        assertEquals(1, hold.remaining(4_999))
        assertFalse(hold.holding(5_000))
        assertEquals(0, hold.remaining(9_000))
    }

    @Test fun defaultCapIsFourSeconds() {
        val hold = SplashHold().apply { start(0) }
        assertTrue(hold.holding(3_999))
        assertFalse(hold.holding(4_000))
    }

    @Test fun releaseEndsTheHoldEarly() {
        val hold = SplashHold().apply { start(0) }
        hold.release()
        assertFalse(hold.holding(1))
    }

    @Test fun secondStartKeepsTheFirst() {
        val hold = SplashHold(capMs = 4_000).apply {
            start(0)
            start(3_000)
        }
        assertFalse(hold.holding(4_000))
    }

    @Test fun handOffContinuesARunningSplash() {
        val hold = SplashHold(capMs = 4_000).apply { start(0) }
        assertEquals(1_500, hold.handOff(2_500))
    }

    @Test fun handOffAfterLaunchUiStartsAFreshBudget() {
        val shown = SplashHold(capMs = 4_000).apply {
            start(0)
            release()
        }
        assertEquals(4_000, shown.handOff(1_000))
        val expired = SplashHold(capMs = 4_000).apply { start(0) }
        assertEquals(4_000, expired.handOff(10_000))
        assertEquals(4_000, SplashHold(capMs = 4_000).handOff(7))
    }

    @Test fun clockGoingBackwardsNeverExceedsTheCap() {
        val hold = SplashHold(capMs = 4_000).apply { start(1_000) }
        assertEquals(4_000, hold.remaining(0))
    }

    @Test fun splashCoversOnlyStatesWithNothingToShow() {
        val hold = SplashHold().apply { start(0) }
        assertTrue(keepSplash(LaunchState.Reading, hold, 10))
        assertTrue(keepSplash(LaunchState.Checking("https://example.com"), hold, 10))
        assertTrue(keepSplash(LaunchState.Ready("https://example.com"), hold, 10))
        assertFalse(keepSplash(LaunchState.Ready("https://example.com"), hold, 4_000))
    }

    @Test fun launchUiEndsTheSplashBudget() {
        val hold = SplashHold().apply { start(0) }
        assertFalse(keepSplash(LaunchState.Picker(), hold, 10))
        // Back to a waiting state after the picker: the splash does not return.
        assertFalse(keepSplash(LaunchState.Checking("https://example.com"), hold, 20))
        assertFalse(keepSplash(LaunchState.Saving, hold, 20))
    }
}
