package com.pickel.pickarecipe.bridge

import androidx.webkit.WebMessageCompat
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ParBridgeTest {
    private val origin = "https://r.example:8443"

    @Test
    fun acceptsOnlyStringsFromTheMainFrameOfTheExactOrigin() {
        assertTrue(ParBridge.accepts(true, origin, "https://r.example:8443", WebMessageCompat.TYPE_STRING))
        assertFalse(ParBridge.accepts(false, origin, "https://r.example:8443", WebMessageCompat.TYPE_STRING))
        assertFalse(ParBridge.accepts(true, origin, "https://r.example", WebMessageCompat.TYPE_STRING))
        assertFalse(ParBridge.accepts(true, origin, "http://r.example:8443", WebMessageCompat.TYPE_STRING))
    }

    @Test
    fun dropsABinaryPayloadEvenFromTheMainFrame() {
        assertFalse(ParBridge.accepts(true, origin, origin, WebMessageCompat.TYPE_ARRAY_BUFFER))
        assertFalse(ParBridge.accepts(false, origin, origin, WebMessageCompat.TYPE_ARRAY_BUFFER))
    }
}
