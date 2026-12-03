package com.pickel.pickarecipe.diagnostics

import java.io.IOException
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Test

class LogRingTest {
    @Test
    fun keepsTheNewestLinesRedactedAndCut() {
        val ring = LogRing(capacity = 3, maxLine = 40)
        (1..5).forEach { ring.add("line $it") }
        ring.add("Bearer abcdef\nsecond line")
        assertEquals(listOf("line 4", "line 5", "Bearer [redacted] second line"), ring.snapshot())
        ring.add("x".repeat(100))
        assertEquals(40, ring.snapshot().last().length)
    }

    @Test
    fun prependsAnEarlierRunsLines() {
        val ring = LogRing(capacity = 3)
        ring.add("new 1")
        ring.add("new 2")
        ring.prepend(listOf("old 1", "old 2", "old 3"))
        assertEquals(listOf("old 3", "new 1", "new 2"), ring.snapshot())
    }

    @Test
    fun formatsWithTheCause() {
        val line = LogRing.format(Instant.parse("2026-12-03T10:00:00Z"), 'W', "Downloads", "write failed", IOException("disk full"))
        assertEquals("2026-12-03T10:00:00Z W/Downloads: write failed (IOException: disk full)", line)
    }
}
