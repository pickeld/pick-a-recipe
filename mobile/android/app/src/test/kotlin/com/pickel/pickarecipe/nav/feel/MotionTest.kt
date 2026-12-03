package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MotionTest {
    @Test fun zeroScaleIsReduced() {
        assertTrue(Motion.reducedFor(0f))
    }

    @Test fun anyOtherScaleKeepsMotion() {
        assertFalse(Motion.reducedFor(1f))
        assertFalse(Motion.reducedFor(0.5f))
        assertFalse(Motion.reducedFor(10f))
    }

    @Test fun anUnreadableSettingKeepsMotion() {
        assertFalse(Motion.reducedFor(null))
    }

    @Test fun reducedScreensHaveNoAnimators() {
        assertNull(Motion.screenAnimations(reduced = true))
        assertArrayEquals(Motion.SCREEN, Motion.screenAnimations(reduced = false))
        assertEquals(4, Motion.SCREEN.size)
    }

    @Test fun reducedDurationsAreZero() {
        assertEquals(0L, Motion.durationMs(reduced = true, ms = 150))
        assertEquals(150L, Motion.durationMs(reduced = false, ms = 150))
    }
}
