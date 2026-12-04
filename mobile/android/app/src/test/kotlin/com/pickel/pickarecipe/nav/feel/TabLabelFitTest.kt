package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertEquals
import org.junit.Test

class TabLabelFitTest {
    @Test
    fun aLabelThatFitsKeepsItsScaledSize() {
        assertEquals(1f, tabLabelFactor(width = 60f, room = 64f), 0f)
        assertEquals(48f, tabLabelSize(basePx = 48f, minPx = 24f, factor = 1f), 0f)
    }

    @Test
    fun aWideLabelShrinksJustEnough() {
        val factor = tabLabelFactor(width = 128f, room = 96f)
        assertEquals(0.75f, factor, 0.001f)
        assertEquals(36f, tabLabelSize(basePx = 48f, minPx = 24f, factor = factor), 0.001f)
    }

    @Test
    fun neverBelowTheUnscaledSize() = assertEquals(24f, tabLabelSize(basePx = 48f, minPx = 24f, factor = 0.2f), 0f)

    @Test
    fun aSmallerThemeSizeIsNotRaised() = assertEquals(20f, tabLabelSize(basePx = 20f, minPx = 24f, factor = 0.5f), 0f)
}
