package com.pickel.pickarecipe

import android.webkit.WebSettings
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pickel.pickarecipe.auth.wrongCallbackVectors
import com.pickel.pickarecipe.server.ParsedHandshake
import com.pickel.pickarecipe.server.URL_VECTORS
import com.pickel.pickarecipe.server.fixture
import com.pickel.pickarecipe.server.normaliseServerUrl
import com.pickel.pickarecipe.server.parseHandshake
import com.pickel.pickarecipe.webview.WebViewVersion
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * The JVM tests again, on Android's runtime: its ICU regex rejected `(?U)` and
 * matches Unicode digits with `\d`, neither of which the JVM shows.
 */
@RunWith(AndroidJUnit4::class)
class DeviceRuntimeTest {
    @Test
    fun normalisesTheSharedVectors() {
        val wrong = URL_VECTORS.mapNotNull { (input, expected) ->
            normaliseServerUrl(input).takeIf { it != expected }?.let { "$input -> $it, want $expected" }
        }
        assertEquals(emptyList<String>(), wrong)
    }

    @Test
    fun parsesOnlyAsciiVersionDigits() {
        assertEquals(120, WebViewVersion.parseMajor("120.0.6099.230"))
        assertEquals(null, WebViewVersion.parseMajor("١٢٠.0"))
        assertEquals(null, WebViewVersion.parseChromeMajor("Chrome/١٢٠.0"))
    }

    @Test
    fun readsThisDevicesWebView() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val provider = WebViewVersion.current(context)
        assertNotNull(provider)
        assertNotNull(WebViewVersion.parseMajor(provider!!.versionName))
        assertNotNull(WebViewVersion.parseChromeMajor(WebSettings.getDefaultUserAgent(context)))
    }

    @Test
    fun parsesTheFixture() {
        assertTrue(parseHandshake(fixture()) is ParsedHandshake.Valid)
        val html = fixture().replace("\"local_auth\":true", "\"local_auth\":<html>")
        assertEquals(ParsedHandshake.Malformed, parseHandshake(html))
    }

    /** Android's java.net.URI and URLDecoder are not the JVM's. */
    @Test
    fun parsesTheCallbackVectors() {
        assertEquals(emptyList<String>(), wrongCallbackVectors())
    }
}
