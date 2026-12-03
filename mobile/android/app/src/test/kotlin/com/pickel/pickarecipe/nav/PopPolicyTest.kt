package com.pickel.pickarecipe.nav

import org.junit.Assert.assertEquals
import org.junit.Test

class PopPolicyTest {
    @Test
    fun popsTheTopScreenWhenOneIsBelow() {
        assertEquals(PopStep.POP, popStep(sheetOpen = false, depth = 1))
        assertEquals(PopStep.POP, popStep(sheetOpen = false, depth = 3))
    }

    @Test
    fun replacesTheOnlyScreenWithThePath() {
        assertEquals(PopStep.REPLACE, popStep(sheetOpen = false, depth = 0))
    }

    @Test
    fun aSheetIsTheTopScreen() {
        assertEquals(PopStep.DISMISS_SHEET, popStep(sheetOpen = true, depth = 0))
        assertEquals(PopStep.DISMISS_SHEET, popStep(sheetOpen = true, depth = 2))
    }
}
