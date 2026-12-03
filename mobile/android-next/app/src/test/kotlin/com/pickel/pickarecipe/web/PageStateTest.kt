package com.pickel.pickarecipe.web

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
    fun scrollRestoreKeepsTryingUntilThePageReachesTheOffset() {
        val restore = ScrollRestore(y = 1_200, attempts = 5)
        assertFalse(restore.tick(current = 0))
        assertFalse(restore.tick(current = 600))
        assertTrue(restore.tick(current = 1_200))
    }

    @Test
    fun scrollRestoreGivesUpAfterItsAttempts() {
        val restore = ScrollRestore(y = 5_000, attempts = 3)
        assertFalse(restore.tick(current = 100))
        assertFalse(restore.tick(current = 100))
        assertTrue(restore.tick(current = 100))
    }
}
