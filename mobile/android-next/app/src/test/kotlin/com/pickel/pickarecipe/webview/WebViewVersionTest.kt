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
            // Arabic-Indic digits: Android's \d would take them.
            "\u0661\u0662\u0660.0" to false,
        )
        cases.forEach { (name, supported) -> assertEquals("$name", supported, WebViewVersion.isSupported(name)) }
        assertEquals(120, WebViewVersion.parseMajor("120.0.6099.230"))
    }

    @Test
    fun readsOtherProvidersFromTheUserAgent() {
        val ua = { major: String -> { "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 Chrome/$major.0.0.0 Mobile" } }
        val google = "com.google.android.webview"
        val vendor = "com.example.webview"
        assertEquals(false, WebViewVersion.isSupported(null, "131.0", ua("131")))
        assertEquals(true, WebViewVersion.isSupported(google, "131.0", ua("90")))
        assertEquals(false, WebViewVersion.isSupported("com.android.webview", "110.0", ua("131")))
        // A vendor numbers its own versionName; the user agent decides.
        assertEquals(true, WebViewVersion.isSupported(vendor, "5.2", ua("131")))
        assertEquals(false, WebViewVersion.isSupported(vendor, "500.0", ua("110")))
        assertEquals(true, WebViewVersion.isSupported(vendor, "5.2", ua("111")))
        // Unreadable: let it through.
        assertEquals(true, WebViewVersion.isSupported(vendor, "5.2") { null })
        assertEquals(true, WebViewVersion.isSupported(vendor, "5.2") { "Mozilla/5.0 Chrome/\u0661\u0662\u0660.0" })
        assertEquals(131, WebViewVersion.parseChromeMajor(ua("131")()))
    }
}
