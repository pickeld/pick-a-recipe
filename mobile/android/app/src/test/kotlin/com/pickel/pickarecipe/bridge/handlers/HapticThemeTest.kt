package com.pickel.pickarecipe.bridge.handlers

import android.view.HapticFeedbackConstants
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
import org.junit.Test

class HapticThemeTest {
    private fun json(raw: String) = Json.parseToJsonElement(raw) as JsonObject

    private fun run(handler: BridgeHandler, component: String, event: String, data: String, visible: Boolean): JsonObject? {
        var answer: JsonObject? = null
        val context = object : BridgeContext {
            override val activity: FragmentActivity get() = error("must not be reached")
            override val view: View get() = error("must not be reached")
            override val visible = visible
        }
        handler.handle(BridgeCodec.decode("""{"id":"r","component":"$component","event":"$event","data":$data}""")!!, context, BridgeReply { answer = it })
        return answer
    }

    @Test
    fun mapsEveryContractStyleToASystemConstant() {
        val styles = listOf("light", "medium", "heavy", "success", "warning", "error", "selection")
        assertEquals(
            listOf(
                HapticFeedbackConstants.KEYBOARD_TAP, HapticFeedbackConstants.VIRTUAL_KEY, HapticFeedbackConstants.LONG_PRESS,
                HapticFeedbackConstants.CONFIRM, HapticFeedbackConstants.REJECT, HapticFeedbackConstants.REJECT,
                HapticFeedbackConstants.SEGMENT_TICK,
            ),
            styles.map { hapticConstant(it, sdk = 34) },
        )
        assertNull(hapticConstant("buzz", sdk = 34))
        assertNull(hapticConstant(null, sdk = 34))
    }

    @Test
    fun fallsBackBelowApi30() {
        assertEquals(HapticFeedbackConstants.VIRTUAL_KEY, hapticConstant("success", sdk = 29))
        assertEquals(HapticFeedbackConstants.LONG_PRESS, hapticConstant("error", sdk = 29))
        assertEquals(HapticFeedbackConstants.LONG_PRESS, hapticConstant("warning", sdk = 29))
        assertEquals(HapticFeedbackConstants.CLOCK_TICK, hapticConstant("selection", sdk = 29))
    }

    @Test
    fun newerConstantsStartAtTheirApi() {
        assertEquals(HapticFeedbackConstants.CLOCK_TICK, hapticConstant("selection", sdk = 33))
        assertEquals(HapticFeedbackConstants.CONFIRM, hapticConstant("success", sdk = 30))
        assertEquals(HapticFeedbackConstants.REJECT, hapticConstant("warning", sdk = 30))
        assertEquals(HapticFeedbackConstants.GESTURE_THRESHOLD_ACTIVATE, refreshHaptic(sdk = 34))
        assertEquals(HapticFeedbackConstants.CONTEXT_CLICK, refreshHaptic(sdk = 33))
    }

    @Test
    fun readsTheReportedAppearance() {
        assertEquals(true, isLightAppearance(json("""{"appearance":"light"}""")))
        assertEquals(false, isLightAppearance(json("""{"appearance":"dark"}""")))
        assertNull(isLightAppearance(json("""{"appearance":"system"}""")))
        assertNull(isLightAppearance(json("""{}""")))
    }

    @Test
    fun aHiddenOrInvalidRequestChangesNothing() {
        val meta = """"metadata":{"url":"","v":2}"""
        assertEquals(json("""{"ok":false,"error":"notVisible"}"""), run(HapticHandler, "haptic", "play", """{"style":"heavy",$meta}""", visible = false))
        assertEquals(json("""{"ok":false,"error":"invalidPayload"}"""), run(HapticHandler, "haptic", "play", """{"style":"buzz",$meta}""", visible = true))
        assertEquals(json("""{"ok":false,"error":"notVisible"}"""), run(ThemeHandler, "theme", "set", """{"appearance":"dark",$meta}""", visible = false))
        assertEquals(json("""{"ok":false,"error":"invalidPayload"}"""), run(ThemeHandler, "theme", "set", """{"appearance":1,$meta}""", visible = true))
    }
}
