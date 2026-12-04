package com.pickel.pickarecipe.bridge.handlers

import android.view.View
import androidx.fragment.app.FragmentActivity
import com.pickel.pickarecipe.bridge.BridgeCodec
import com.pickel.pickarecipe.bridge.BridgeContext
import com.pickel.pickarecipe.bridge.BridgeReply
import com.pickel.pickarecipe.bridge.ParBridge
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BrowserHandlerTest {
    private fun json(raw: String) = Json.parseToJsonElement(raw) as JsonObject

    private fun run(data: String, visible: Boolean = true): JsonObject? {
        var answer: JsonObject? = null
        val context = object : BridgeContext {
            override val activity: FragmentActivity get() = error("must not be reached")
            override val view: View get() = error("must not be reached")
            override val visible = visible
        }
        val request = BridgeCodec.decode("""{"id":"r","component":"browser","event":"open","data":$data}""")!!
        BrowserHandler.handle(request, context, BridgeReply { answer = it })
        return answer
    }

    @Test
    fun youTubeLinksGoToTheApp() {
        assertEquals(BrowserTarget.APP, BrowserLinks.target("https://www.youtube.com/watch?v=abc&t=95s"))
        assertEquals(BrowserTarget.APP, BrowserLinks.target("https://youtu.be/abc?t=95"))
        assertEquals(BrowserTarget.APP, BrowserLinks.target("https://m.YouTube.com/shorts/abc"))
        assertEquals(BrowserTarget.APP, BrowserLinks.target("http://youtube.com./watch?v=abc"))
    }

    @Test
    fun otherSitesOpenInACustomTab() {
        assertEquals(BrowserTarget.TAB, BrowserLinks.target("https://example.com/recipe"))
        assertEquals(BrowserTarget.TAB, BrowserLinks.target("https://notyoutube.com/watch?v=abc"))
        assertEquals(BrowserTarget.TAB, BrowserLinks.target("https://youtube.com.evil.example/watch"))
    }

    @Test
    fun opensOnlyAnAbsoluteHttpUrl() {
        assertNull(BrowserLinks.target("javascript:alert(1)"))
        assertNull(BrowserLinks.target("intent://x#Intent;scheme=https;end"))
        assertNull(BrowserLinks.target("/library/12"))
        assertNull(BrowserLinks.target("https://"))
        assertNull(BrowserLinks.target("https://exa mple.com"))
    }

    @Test
    fun refusesABadOrHiddenRequestBeforeTouchingTheActivity() {
        val meta = """"metadata":{"url":"","v":4}"""
        assertEquals(json("""{"ok":false,"error":"invalidUrl"}"""), run("""{"url":"ftp://x",$meta}"""))
        assertEquals(json("""{"ok":false,"error":"invalidUrl"}"""), run("""{$meta}"""))
        assertEquals(json("""{"ok":false,"error":"notVisible"}"""), run("""{"url":"https://youtu.be/abc",$meta}""", visible = false))
    }

    @Test
    fun declaresTheBrowserComponent() {
        assertTrue("browser" in ParBridge.COMPONENTS)
    }
}
