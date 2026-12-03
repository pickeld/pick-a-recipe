package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PullRefreshTest {
    private val ready = PullState(routeAllows = true, canEmit = true, overlayOpen = false, scrollY = 0)

    @Test
    fun pullsOnlyAtTheTopOfAnAllowedReadyPageWithNoOverlay() {
        assertTrue(RefreshGate.canPull(ready))
        assertFalse(RefreshGate.canPull(ready.copy(routeAllows = false)))
        assertFalse(RefreshGate.canPull(ready.copy(canEmit = false)))
        assertFalse(RefreshGate.canPull(ready.copy(overlayOpen = true)))
        assertFalse(RefreshGate.canPull(ready.copy(scrollY = 1)))
        // Overscroll can report a negative offset for a frame; that is still the top.
        assertTrue(RefreshGate.canPull(ready.copy(scrollY = -3)))
    }

    private class FakeScheduler : Scheduler {
        var now = 0L
        val pending = mutableListOf<Pair<Long, () -> Unit>>()

        override fun schedule(delayMs: Long, action: () -> Unit): Cancel {
            val entry = (now + delayMs) to action
            pending += entry
            return Cancel { pending.remove(entry) }
        }

        fun advance(ms: Long) {
            now += ms
            pending.filter { it.first <= now }.forEach { pending.remove(it); it.second() }
        }
    }

    private val scheduler = FakeScheduler()
    private var stops = 0
    private val session = RefreshSession(scheduler) { stops++ }

    @Test
    fun refreshDoneStopsTheSpinnerAndCancelsTheTimeout() {
        var sent = 0
        assertTrue(session.start { sent++; true })
        assertTrue(session.active)
        assertEquals(1, sent)
        scheduler.advance(2_000)
        session.done()
        assertEquals(1, stops)
        assertFalse(session.active)
        assertTrue(scheduler.pending.isEmpty())
        scheduler.advance(20_000)
        assertEquals(1, stops)
    }

    @Test
    fun aPageThatNeverAnswersStopsAfterTenSeconds() {
        session.start { true }
        scheduler.advance(RefreshSession.TIMEOUT_MS - 1)
        assertEquals(0, stops)
        scheduler.advance(1)
        assertEquals(1, stops)
        assertFalse(session.active)
        // A late refreshDone after the timeout changes nothing.
        session.done()
        assertEquals(1, stops)
    }

    @Test
    fun aPageThatCannotTakeTheEventStopsAtOnce() {
        assertFalse(session.start { false })
        assertEquals(1, stops)
        assertFalse(session.active)
        assertTrue(scheduler.pending.isEmpty())
    }

    @Test
    fun aSecondPullWhileRefreshingSendsNothing() {
        var sent = 0
        session.start { sent++; true }
        session.start { sent++; true }
        assertEquals(1, sent)
        assertEquals(1, scheduler.pending.size)
    }

    @Test
    fun cancelDropsTheTimeoutWithoutStopping() {
        session.start { true }
        session.cancel()
        scheduler.advance(RefreshSession.TIMEOUT_MS)
        assertEquals(0, stops)
        assertFalse(session.active)
        session.done()
        assertEquals(0, stops)
    }
}
