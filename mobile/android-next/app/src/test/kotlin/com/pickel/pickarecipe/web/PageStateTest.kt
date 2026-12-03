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
