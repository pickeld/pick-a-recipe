package com.pickel.pickarecipe.bridge

import androidx.webkit.WebMessageCompat
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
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

    @Test
    fun aReplyEchoesTheRequestAndTheUrlOfTheDocumentThatSentIt() {
        val raw = """{"id":"p-7","component":"download","event":"save","data":{"base64":"eA==","metadata":{"url":"https://r.example:8443/settings","v":1}}}"""
        val request = BridgeCodec.decode(raw)!!
        val reply = Json.parseToJsonElement(ParBridge.replyJson(request, buildJsonObject { put("ok", true) })) as JsonObject
        assertEquals(JsonPrimitive("p-7"), reply["id"])
        assertEquals(JsonPrimitive("download"), reply["component"])
        assertEquals(JsonPrimitive("save"), reply["event"])
        val data = reply["data"] as JsonObject
        assertEquals(JsonPrimitive(true), data["ok"])
        assertEquals(JsonPrimitive("https://r.example:8443/settings"), (data["metadata"] as JsonObject)["url"])
    }

    @Test
    fun proxyRepliesReachParReceiveInTheMainFrameOnly() {
        assertTrue("window.top !== window" in ParBridge.REPLY_SCRIPT)
        assertTrue("window.ParBridge" in ParBridge.REPLY_SCRIPT)
        assertTrue("window.__par.receive(event.data)" in ParBridge.REPLY_SCRIPT)
        assertTrue("download" in ParBridge.COMPONENTS)
    }
}
