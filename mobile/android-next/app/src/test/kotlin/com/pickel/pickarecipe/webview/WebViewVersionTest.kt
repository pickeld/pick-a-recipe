package com.pickel.pickarecipe.webview

import org.junit.Assert.assertEquals
import org.junit.Test

class WebViewVersionTest {
    @Test
    fun comparesTheDecimalMajor() {
        val cases = mapOf(
            "110.0.5481.153" to false,
            "111.0.5563.116" to true,
            "112" to true,
            "1000.0" to true,
            null to false,
            "" to false,
            "beta" to false,
            "111beta" to false,
            " 120.0" to false,
            "99999999999.0" to false,
        )
        cases.forEach { (name, supported) -> assertEquals("$name", supported, WebViewVersion.isSupported(name)) }
        assertEquals(120, WebViewVersion.parseMajor("120.0.6099.230"))
    }
}
