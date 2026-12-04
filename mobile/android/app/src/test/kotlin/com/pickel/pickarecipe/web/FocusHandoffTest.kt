package com.pickel.pickarecipe.web

import org.junit.Assert.assertEquals
import org.junit.Test

class FocusHandoffTest {
    @Test
    fun waitsUntilTheWebSettled() {
        assertEquals(FocusHandoff.WAIT, focusHandoff("\"00\"", timedOut = false))
        assertEquals(FocusHandoff.WAIT, focusHandoff("\"01\"", timedOut = false))
    }

    @Test
    fun aSettledScreenWithAFocusedElementTakesInputFocus() {
        assertEquals(FocusHandoff.FOCUS, focusHandoff("\"11\"", timedOut = false))
        assertEquals(FocusHandoff.FOCUS, focusHandoff("\"01\"", timedOut = true))
    }

    @Test
    fun withNothingFocusedTheWebViewNeverTakesFocus() {
        // Chromium would report its root: TalkBack reads "<title>, Webview".
        assertEquals(FocusHandoff.SKIP, focusHandoff("\"10\"", timedOut = false))
        assertEquals(FocusHandoff.SKIP, focusHandoff("\"00\"", timedOut = true))
    }

    @Test
    fun aFailedScriptWaitsThenSkips() {
        assertEquals(FocusHandoff.WAIT, focusHandoff(null, timedOut = false))
        assertEquals(FocusHandoff.WAIT, focusHandoff("null", timedOut = false))
        assertEquals(FocusHandoff.SKIP, focusHandoff(null, timedOut = true))
        assertEquals(FocusHandoff.SKIP, focusHandoff("null", timedOut = true))
    }
}
