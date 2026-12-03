package com.pickel.pickarecipe.nav

import org.junit.Assert.assertEquals
import org.junit.Test

class SheetBackTest {
    @Test
    fun backInASheetClosesItsOverlayFirstThenDismissesIt() {
        assertEquals(SheetBack.CLOSE_OVERLAY, sheetBack(overlayOpen = true))
        assertEquals(SheetBack.DISMISS, sheetBack(overlayOpen = false))
    }
}
