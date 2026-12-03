package com.pickel.pickarecipe.web

import com.pickel.pickarecipe.nav.BackOwner
import com.pickel.pickarecipe.nav.backOwner
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PageStateTest {
    @Test
    fun aDocumentIsReadyOnlyAfterFinishingAndItsFirstRender() {
        val gate = DocumentGate()
        assertEquals(emptyList<String>(), gate.finished())
        assertFalse(gate.ready)
        assertEquals(emptyList<String>(), gate.rendered())
        assertTrue(gate.ready)
    }

    @Test
    fun aRenderBeforeOnPageFinishedWaitsForIt() {
        val gate = DocumentGate()
        gate.rendered()
        assertFalse(gate.ready)
        gate.finished()
        assertTrue(gate.ready)
    }

    @Test
    fun appResumedWaitsForALoadingDocumentAndGoesOutOnce() {
        val gate = DocumentGate()
        gate.finished()
        assertTrue(gate.queue("appResumed"))
        assertTrue(gate.queue("appResumed"))
        assertEquals(listOf("appResumed"), gate.rendered())
        assertEquals(emptyList<String>(), gate.rendered())
        assertFalse(gate.queue("appResumed"))
    }

    @Test
    fun aNewDocumentDropsWhatTheOldOneQueued() {
        val gate = DocumentGate()
        gate.queue("appResumed")
        gate.reset()
        gate.finished()
        assertEquals(emptyList<String>(), gate.rendered())
    }

    @Test
    fun aDocumentGoingAwayWithItsOverlayOpenHandsBackToTheShell() {
        var closed = 0
        val overlay = OverlayState { closed++ }
        overlay.reported(true)
        assertEquals(BackOwner.WEB_OVERLAY, backOwner(overlay.open, depth = 0, tab = "extract", homeTab = "extract"))

        overlay.reset()
        assertEquals("the host recomputes Back once", 1, closed)
        assertEquals(BackOwner.SYSTEM, backOwner(overlay.open, depth = 0, tab = "extract", homeTab = "extract"))
        overlay.reset()
        assertEquals("nothing was open the second time", 1, closed)
    }

    @Test
    fun theOverlayClosingInThePageLeavesBackToItsOwnMessage() {
        var closed = 0
        val overlay = OverlayState { closed++ }
        overlay.reported(true)
        overlay.reported(false)
        overlay.reset()
        assertFalse(overlay.open)
        assertEquals(0, closed)
    }

    @Test
    fun aMainFrameLoadIsOkOnlyWhenItCommitsWithoutAnError() {
        val load = MainFrameLoad()
        load.loading()
        assertFalse("aborted before it committed", load.ok)
        load.failed()
        load.committed()
        assertFalse("a 503 commits its error page", load.ok)
        load.committed()
        assertFalse("nothing after an error counts", load.ok)
        load.loading()
        load.committed()
        assertTrue(load.ok)
    }

    @Test
    fun scrollRestoreOutlastsASlowLoadUntilThePageReachesTheOffset() {
        val restore = ScrollRestore(y = 1_200, startedAt = 1_000)
        assertFalse(restore.tick(current = 0, now = 1_100))
        assertFalse(restore.tick(current = 0, now = 9_000))
        assertFalse(restore.tick(current = 600, now = 12_000))
        assertTrue(restore.tick(current = 1_200, now = 12_100))
    }

    @Test
    fun scrollRestoreGivesUpAtItsCap() {
        val restore = ScrollRestore(y = 5_000, startedAt = 1_000)
        assertFalse(restore.tick(current = 100, now = 15_999))
        assertTrue(restore.tick(current = 100, now = 16_000))
    }
}
