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

    @Test fun handOffCarriesTheLaunchDeadline() {
        val hold = SplashHold(capMs = 4_000).apply { start(1_000) }
        assertEquals(5_000, hold.handOffDeadline(2_500))
        assertEquals(2_500, SplashHold.coverMs(5_000, 2_500, capMs = 4_000))
    }

    @Test fun handshakeJustAfterTheSystemSplashExpiredSkipsTheCover() {
        // The budget is spent once: no second 4 s for the cover.
        val hold = SplashHold(capMs = 4_000).apply { start(0) }
        assertFalse(hold.holding(4_050))
        val deadline = hold.handOffDeadline(4_050)
        assertEquals(4_000, deadline)
        assertEquals(0, SplashHold.coverMs(deadline, 4_050, capMs = 4_000))
        assertEquals(0, SplashHold.coverMs(deadline, 4_000, capMs = 4_000))
    }

    @Test fun handOffAfterLaunchUiStartsAFreshBudget() {
        val shown = SplashHold(capMs = 4_000).apply {
            start(0)
            release()
        }
        assertEquals(11_000, shown.handOffDeadline(7_000))
        assertEquals(4_000, SplashHold.coverMs(11_000, 7_000, capMs = 4_000))
    }

    @Test fun restartIsANewLaunch() {
        val hold = SplashHold(capMs = 4_000).apply {
            start(0)
            release()
            restart(60_000)
        }
        assertTrue(hold.holding(60_001))
        assertEquals(64_000, hold.handOffDeadline(61_000))
    }

    @Test fun coverRejectsMissingOrForeignDeadlines() {
        // No extra (0) and a deadline from before a reboot both show no cover.
        assertEquals(0, SplashHold.coverMs(0, 5_000))
        assertEquals(0, SplashHold.coverMs(900_000, 5_000))
        assertEquals(SplashHold.CAP_MS, SplashHold.coverMs(5_000 + SplashHold.CAP_MS, 5_000))
    }

    @Test fun coverStopsInterceptingAtTheDeadlineOrOnRelease() {
        assertTrue(SplashHold.coverIntercepts(released = false, deadline = 4_000, now = 3_999))
        assertFalse(SplashHold.coverIntercepts(released = false, deadline = 4_000, now = 4_000))
        // Fading out after visitRendered: touches already reach the page.
        assertFalse(SplashHold.coverIntercepts(released = true, deadline = 4_000, now = 1_000))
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
        assertTrue(keepSplash(LaunchState.Working(), hold, 10))
        assertFalse(keepSplash(LaunchState.Ready("https://example.com"), hold, 4_000))
    }

    @Test fun launchUiEndsTheSplashBudget() {
        val hold = SplashHold().apply { start(0) }
        assertFalse(keepSplash(LaunchState.Picker(), hold, 10))
        // Back to a waiting state after the picker: the splash does not return.
        assertFalse(keepSplash(LaunchState.Checking("https://example.com"), hold, 20))
        assertFalse(keepSplash(LaunchState.Saving, hold, 20))
    }

    @Test fun signOutAndSignInEndTheSplashBudget() {
        for (state in listOf(
            LaunchState.Working(signingOut = true),
            LaunchState.ConfirmServerChange("https://a.example", "https://b.example"),
        )) {
            val hold = SplashHold().apply { start(0) }
            assertFalse(keepSplash(state, hold, 10))
            assertFalse(keepSplash(LaunchState.Working(), hold, 20))
        }
    }
}
