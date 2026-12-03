package com.pickel.pickarecipe.bridge

import android.view.View
import androidx.fragment.app.FragmentActivity
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BridgeHandlersTest {
    private val context = object : BridgeContext {
        override val activity: FragmentActivity get() = error("unused")
        override val view: View get() = error("unused")
        override val visible = true
    }

    private fun request(component: String, event: String) =
        BridgeCodec.decode("""{"id":"r-1","component":"$component","event":"$event","data":{"metadata":{"url":"","v":2}}}""")!!

    @Test
    fun dispatchesByComponentAndEventAndRepliesOnce() {
        val replies = mutableListOf<JsonObject>()
        val handlers = BridgeHandlers(mapOf("alert.confirm" to BridgeHandler { _, _, reply ->
            reply.send(buildJsonObject { put("confirmed", true) })
            reply.send(buildJsonObject { put("confirmed", false) })
        }))
        assertTrue(handlers.dispatch(request("alert", "confirm"), context) { replies += it })
        assertEquals(listOf(buildJsonObject { put("confirmed", true) }), replies)
    }

    @Test
    fun leavesAnUnknownRequestToTheCaller() {
        val replies = mutableListOf<JsonObject>()
        val handlers = BridgeHandlers(mapOf("alert.confirm" to BridgeHandler { _, _, reply -> reply.send(JsonObject(emptyMap())) }))
        assertFalse(handlers.dispatch(request("alert", "show"), context) { replies += it })
        assertFalse(handlers.dispatch(request("menu", "confirm"), context) { replies += it })
        assertEquals(emptyList<JsonObject>(), replies)
    }

    @Test
    fun aThrowingHandlerAnswersFailedUnlessItAlreadyReplied() {
        val replies = mutableListOf<JsonObject>()
        val handlers = BridgeHandlers(mapOf(
            "share.open" to BridgeHandler { _, _, _ -> throw IllegalStateException("boom") },
            "clipboard.write" to BridgeHandler { _, _, reply ->
                reply.send(buildJsonObject { put("ok", true) })
                throw IllegalStateException("late")
            },
        ))
        handlers.dispatch(request("share", "open"), context) { replies += it }
        handlers.dispatch(request("clipboard", "write"), context) { replies += it }
        assertEquals(listOf(JsonPrimitive("failed"), null), replies.map { it["error"] })
        assertEquals(JsonPrimitive(true), replies[1]["ok"])
    }

    @Test
    fun listsEachRegisteredComponentOnce() {
        val noop = BridgeHandler { _, _, _ -> }
        val handlers = BridgeHandlers(mapOf("timers.start" to noop, "timers.list" to noop, "menu.show" to noop))
        assertEquals(listOf("timers", "menu"), handlers.components)
    }

    @Test
    fun theBridgeDeclaresTheRegisteredDialogs() {
        assertTrue(ParBridge.COMPONENTS.containsAll(listOf("page", "toast", "download", "alert", "menu", "select", "share", "clipboard", "haptic", "theme", "wakeLock", "timers")))
        assertEquals(ParBridge.COMPONENTS.distinct(), ParBridge.COMPONENTS)
    }
}
