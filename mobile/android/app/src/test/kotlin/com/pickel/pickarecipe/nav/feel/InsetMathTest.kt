package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class InsetMathTest {
    private val bars = Edges(left = 10, top = 60, right = 20, bottom = 48)

    @Test
    fun tabBarScreenPadsBarsButLeavesTheBottomToTheTabBar() {
        val layout = insetLayout(bars, ime = 0, fullscreen = false)
        assertEquals(Edges(10, 60, 20, 0), layout.padding)
        assertEquals(Edges(10, 60, 20, 0), layout.consumed)
        assertEquals(Edges.ZERO, layout.page)
    }

    @Test
    fun keyboardOnATabBarScreenPadsOnlyWhatIsAboveTheNavigationBar() {
        // The IME inset includes the 48 px navigation bar the tab bar pads itself.
        val layout = insetLayout(bars, ime = 900, fullscreen = false)
        assertEquals(852, layout.padding.bottom)
        assertEquals(0, layout.consumed.bottom)
        assertEquals(900, layout.padding.bottom + bars.bottom)
    }

    @Test
    fun keyboardShorterThanTheNavigationBarNeverPadsNegative() {
        assertEquals(0, insetLayout(bars, ime = 30, fullscreen = false).padding.bottom)
        assertEquals(0, insetLayout(bars, ime = -5, fullscreen = false).padding.bottom)
    }

    @Test
    fun fullscreenGetsNoBarPaddingAndHandsTheBarsToThePage() {
        val layout = insetLayout(bars, ime = 0, fullscreen = true)
        assertEquals(Edges.ZERO, layout.padding)
        assertEquals(Edges.ZERO, layout.consumed)
        assertEquals(bars, layout.page)
    }

    @Test
    fun fullscreenStillGetsTheKeyboardAndThePageDropsTheCoveredBottom() {
        val open = insetLayout(bars, ime = 900, fullscreen = true)
        assertEquals(Edges(bottom = 900), open.padding)
        assertEquals(bars.copy(bottom = 0), open.page)
        // Mid-animation: the keyboard covers part of the navigation bar.
        assertEquals(bars.copy(bottom = 18), insetLayout(bars, ime = 30, fullscreen = true).page)
    }

    @Test
    fun compactHeightWindowHidesTheTabBarWhileTheKeyboardIsOpen() {
        // Phone landscape or a short split-screen window: toolbar + tabs + IME leave no page.
        assertFalse(showTabBar(fullscreen = false, imeOpen = true, windowHeightDp = 360))
        assertFalse(showTabBar(fullscreen = false, imeOpen = true, windowHeightDp = COMPACT_HEIGHT_DP - 1))
        assertTrue(showTabBar(fullscreen = false, imeOpen = false, windowHeightDp = 360))
    }

    @Test
    fun tallWindowKeepsTheTabBarAboveTheKeyboard() {
        assertTrue(showTabBar(fullscreen = false, imeOpen = true, windowHeightDp = COMPACT_HEIGHT_DP))
        assertTrue(showTabBar(fullscreen = false, imeOpen = true, windowHeightDp = 800))
        // Unknown height counts as tall.
        assertTrue(showTabBar(fullscreen = false, imeOpen = true, windowHeightDp = 0))
    }

    @Test
    fun fullscreenNeverShowsTheTabBar() {
        for (imeOpen in listOf(false, true)) for (height in listOf(0, 360, 800)) {
            assertFalse(showTabBar(fullscreen = true, imeOpen = imeOpen, windowHeightDp = height))
        }
    }

    @Test
    fun tabScreenWithTheTabBarHiddenForTheKeyboardPadsTheWholeKeyboard() {
        val open = insetLayout(bars, ime = 500, fullscreen = false, tabBar = false)
        assertEquals(Edges(10, 60, 20, 500), open.padding)
        assertEquals(bars, open.consumed)
        assertEquals(Edges.ZERO, open.page)
        // Not fullscreen: the page is not handed the bars, unlike cook mode.
        assertEquals(bars.copy(bottom = 0), insetLayout(bars, ime = 500, fullscreen = true, tabBar = false).page)
        // Mid-animation below the navigation bar: the root still pads the bar.
        assertEquals(48, insetLayout(bars, ime = 30, fullscreen = false, tabBar = false).padding.bottom)
    }

    @Test
    fun cssPixelsDivideByDensityAndDropTrailingZeros() {
        assertEquals("24px", cssPx(63, 2.625f))
        assertEquals("20.5px", cssPx(41, 2f))
        assertEquals("16.67px", cssPx(50, 3f))
        assertEquals("0px", cssPx(0, 3f))
        assertEquals("7px", cssPx(7, 0f))
    }

    @Test
    fun scriptSetsBothVariableFamiliesInTopRightBottomLeftOrder() {
        val script = insetScript(Edges(left = 4, top = 2, right = 6, bottom = 8), 2f)
        for ((edge, value) in listOf("top" to "1px", "right" to "3px", "bottom" to "4px", "left" to "2px")) {
            assertTrue(script, script.contains("'--native-inset-$edge','$value'"))
            assertTrue(script, script.contains("'--inset-$edge','$value'"))
        }
        assertTrue(script.startsWith("(function(){") && script.endsWith("})()"))
    }
}
