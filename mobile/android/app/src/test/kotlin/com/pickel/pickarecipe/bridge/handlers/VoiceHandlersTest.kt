package com.pickel.pickarecipe.bridge.handlers

import android.view.View
import androidx.fragment.app.FragmentActivity
import com.pickel.pickarecipe.bridge.BridgeCodec
import com.pickel.pickarecipe.bridge.BridgeContext
import com.pickel.pickarecipe.bridge.BridgeHandlers
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Wave 2 `voice.*` (bridge level 4): what is registered, and payloads refused before any engine runs. */
class VoiceHandlersTest {
    private object NoActivity : BridgeContext {
        override val activity: FragmentActivity get() = error("must not be reached")
        override val view: View get() = error("unused")
        override val visible = true
    }

    private fun request(event: String, data: String) = BridgeCodec.decode(
        """{"id":"v-1","component":"voice","event":"$event","data":{$data"metadata":{"url":"","v":4}}}""",
    )!!

    @Test
    fun everyEventIsRegisteredAndVoiceIsAdvertised() {
        listOf("status", "speak", "listen", "stop", "downloadModel", "openSettings").forEach {
            assertTrue(it, BridgeHandlers.key("voice", it) in ChromeHandlers.ALL)
        }
        assertTrue("voice" in ChromeHandlers.registry().components)
    }

    @Test
    fun anInvalidPayloadIsRefusedBeforeAnythingRuns() {
        val handlers = ChromeHandlers.registry()
        val bad = mapOf(
            "status" to listOf("", """"lang":"fr","""),
            "speak" to listOf(""""lang":"en",""", """"text":"hi",""", """"text":"${"a".repeat(4001)}","lang":"en","""),
            "listen" to listOf(""""lang":"he",""", """"lang":"he","maxMs":500,""", """"lang":"he","maxMs":20000,"""),
            "downloadModel" to listOf(""""lang":"de","""),
        )
        for ((event, payloads) in bad) {
            for (data in payloads) {
                val replies = mutableListOf<JsonObject>()
                assertTrue(handlers.dispatch(request(event, data), NoActivity) { replies += it })
                assertEquals("$event $data", listOf(outcome("invalidPayload")), replies)
            }
        }
    }
}
