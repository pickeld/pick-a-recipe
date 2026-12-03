package com.pickel.pickarecipe.bridge.handlers

import android.view.View
import androidx.fragment.app.FragmentActivity
import com.pickel.pickarecipe.bridge.BridgeCodec
import com.pickel.pickarecipe.bridge.BridgeContext
import com.pickel.pickarecipe.bridge.BridgeHandlers
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** P2-9 `push.*` (bridge level 3): the reply shapes platform.ts reads, and what is registered. */
class PushHandlersTest {
    private object NoActivity : BridgeContext {
        override val activity: FragmentActivity get() = error("must not be reached")
        override val view: View get() = error("unused")
        override val visible = true
    }

    private fun request(event: String, data: String) = BridgeCodec.decode(
        """{"id":"p-1","component":"push","event":"$event","data":{$data"metadata":{"url":"","v":3}}}""",
    )!!

    @Test
    fun everyEventIsRegisteredAndPushIsAdvertised() {
        listOf("status", "enable", "disable", "language").forEach { assertTrue(it, BridgeHandlers.key("push", it) in ChromeHandlers.ALL) }
        assertTrue("push" in ChromeHandlers.registry().components)
    }

    @Test
    fun aLanguageOutsideEnAndHeIsRefusedBeforeAnythingRuns() {
        val handlers = ChromeHandlers.registry()
        for (event in listOf("enable", "language")) {
            for (data in listOf("", """"lang":"fr",""", """"lang":1,""")) {
                val replies = mutableListOf<JsonObject>()
                assertTrue(handlers.dispatch(request(event, data), NoActivity) { replies += it })
                assertEquals(listOf(outcome("invalidPayload")), replies)
            }
        }
    }

    @Test
    fun statusCarriesOkAndEveryField() {
        val expected = buildJsonObject {
            put("ok", true)
            put("supported", true)
            put("enabled", false)
            put("permission", "default")
        }
        assertEquals(expected, pushStatus(supported = true, enabled = false, permission = "default"))
    }
}
