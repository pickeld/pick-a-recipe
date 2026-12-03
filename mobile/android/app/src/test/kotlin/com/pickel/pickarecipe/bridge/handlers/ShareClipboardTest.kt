package com.pickel.pickarecipe.bridge.handlers

import android.view.View
import androidx.fragment.app.FragmentActivity
import com.pickel.pickarecipe.bridge.BridgeCodec
import com.pickel.pickarecipe.bridge.BridgeContext
import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.bridge.BridgeReply
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class ShareClipboardTest {
    private fun json(raw: String) = Json.parseToJsonElement(raw) as JsonObject

    private fun context(visible: Boolean) = object : BridgeContext {
        override val activity: FragmentActivity get() = error("must not be reached")
        override val view: View get() = error("must not be reached")
        override val visible = visible
    }

    private fun run(handler: BridgeHandler, component: String, event: String, data: String, visible: Boolean = true): JsonObject? {
        var answer: JsonObject? = null
        val request = BridgeCodec.decode("""{"id":"r","component":"$component","event":"$event","data":$data}""")!!
        handler.handle(request, context(visible), BridgeReply { answer = it })
        return answer
    }

    @Test
    fun sharesTheUrlAfterAnyText() {
        assertEquals(ShareRequest("https://r.example/s/abc", null), ShareRequest.parse(json("""{"url":"https://r.example/s/abc"}""")))
        assertEquals(
            ShareRequest("Try this\nhttps://r.example/s/abc", "Soup"),
            ShareRequest.parse(json("""{"url":"https://r.example/s/abc","title":"Soup","text":" Try this "}""")),
        )
        assertEquals(ShareRequest("http://192.168.1.4:8080/s/x", null), ShareRequest.parse(json("""{"url":"http://192.168.1.4:8080/s/x","title":" ","text":""}""")))
    }

    @Test
    fun sharesOnlyAnHttpUrl() {
        assertNull(ShareRequest.parse(json("""{"url":"javascript:alert(1)"}""")))
        assertNull(ShareRequest.parse(json("""{"url":"/s/abc"}""")))
        assertNull(ShareRequest.parse(json("""{"url":"https://"}""")))
        assertNull(ShareRequest.parse(json("""{"title":"Soup"}""")))
    }

    @Test
    fun refusesABadOrHiddenShareBeforeTouchingTheActivity() {
        val meta = """"metadata":{"url":"","v":2}"""
        assertEquals(json("""{"ok":false,"error":"invalidUrl"}"""), run(ShareHandler, "share", "open", """{"url":"ftp://x",$meta}"""))
        assertEquals(
            json("""{"ok":false,"error":"notVisible"}"""),
            run(ShareHandler, "share", "open", """{"url":"https://r.example/",$meta}""", visible = false),
        )
    }

    @Test
    fun answersOpenedOnlyOnceTheChooserIsQueued() {
        var started = 0
        assertEquals(json("""{"ok":true}"""), startOutcome { started++ })
        assertEquals(1, started)
        // ActivityNotFoundException is an android.jar stub here, so a stand-in plays it.
        assertEquals(
            json("""{"ok":false,"error":"noShareTarget"}"""),
            startOutcome({ it is UnsupportedOperationException }) { throw UnsupportedOperationException("no chooser") },
        )
        assertThrows(IllegalStateException::class.java) { startOutcome { throw IllegalStateException("other") } }
    }

    @Test
    fun refusesABadHugeOrHiddenCopyBeforeTouchingTheActivity() {
        val meta = """"metadata":{"url":"","v":1}"""
        assertEquals(json("""{"ok":false,"error":"invalidPayload"}"""), run(ClipboardHandler, "clipboard", "write", """{"text":7,$meta}"""))
        val huge = "x".repeat(MAX_CLIP_CHARS + 1)
        assertEquals(json("""{"ok":false,"error":"tooLarge"}"""), run(ClipboardHandler, "clipboard", "write", """{"text":"$huge",$meta}"""))
        assertEquals(
            json("""{"ok":false,"error":"notVisible"}"""),
            run(ClipboardHandler, "clipboard", "write", """{"text":"link",$meta}""", visible = false),
        )
    }

    @Test
    fun answersInTheShapePlatformTsReads() {
        assertEquals(json("""{"ok":true}"""), outcome())
        assertEquals(json("""{"ok":false,"error":"x"}"""), outcome("x"))
    }
}
