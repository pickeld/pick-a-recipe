package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertEquals
import org.junit.Test

class StatusBarsTest {
    @Test
    fun aPageOrSheetFollowsTheNativeThemeWhateverThePageReports() {
        for (chrome in listOf(ScreenChrome.PAGE, ScreenChrome.SHEET)) {
            for (web in listOf(true, false, null)) {
                assertEquals("$chrome web=$web", true, lightSystemBars(chrome, web, nativeLight = true))
                assertEquals("$chrome web=$web", false, lightSystemBars(chrome, web, nativeLight = false))
            }
        }
    }

    @Test
    fun aFullscreenPageIsBehindTheBarsSoItsThemeWins() {
        assertEquals(true, lightSystemBars(ScreenChrome.FULLSCREEN, webLight = true, nativeLight = false))
        assertEquals(false, lightSystemBars(ScreenChrome.FULLSCREEN, webLight = false, nativeLight = true))
    }

    @Test
    fun aFullscreenPageThatHasNotReportedFallsBackToTheNativeTheme() {
        assertEquals(true, lightSystemBars(ScreenChrome.FULLSCREEN, webLight = null, nativeLight = true))
        assertEquals(false, lightSystemBars(ScreenChrome.FULLSCREEN, webLight = null, nativeLight = false))
    }
}
