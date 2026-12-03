package com.pickel.pickarecipe.bridge

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BridgeCodecTest {
    private val valid = """{"id":"a-1","component":"toast","event":"show",
        "data":{"message":"Hi","kind":"info","key":"k","metadata":{"url":"https://r.example/","v":1}}}"""

    @Test
    fun decodesTheEnvelope() {
        val envelope = BridgeCodec.decode(valid)!!
        assertEquals("a-1", envelope.id)
        assertEquals("toast", envelope.component)
        assertEquals("show", envelope.event)
        assertEquals("Hi", envelope.string("message"))
        assertNull(envelope.string("absent"))
    }

    @Test
    fun refusesMalformedEnvelopes() {
        val bad = listOf(
            null, "", "[]", "not json",
            """{"id":"","component":"toast","event":"show","data":{"metadata":{"url":"","v":1}}}""",
            """{"id":1,"component":"toast","event":"show","data":{"metadata":{"url":"","v":1}}}""",
            """{"id":"a","component":"toast","event":"show","data":{}}""",
            """{"id":"a","component":"toast","event":"show","data":{"metadata":{"v":1}}}""",
            """{"id":"a","component":"toast","event":"show","data":{"metadata":{"url":"","v":"1"}}}""",
            """{"id":"a","component":"toast","event":"show","data":{"metadata":{"url":"","v":0}}}""",
            """{"id":"a","component":"toast","event":"show","data":{"metadata":{"url":"","v":1.5}}}""",
        )
        bad.forEach { assertNull(it, BridgeCodec.decode(it)) }
    }

    @Test
    fun repliesEchoIdComponentAndEvent() {
        val request = BridgeCodec.decode(valid)!!
        val reply = Json.parseToJsonElement(BridgeCodec.reply(request, buildJsonObject { put("ok", true) }, "https://r.example/x")).jsonObject
        assertEquals("a-1", reply["id"]!!.jsonPrimitive.content)
        assertEquals("toast", reply["component"]!!.jsonPrimitive.content)
        assertEquals("show", reply["event"]!!.jsonPrimitive.content)
        val metadata = reply["data"]!!.jsonObject["metadata"]!!.jsonObject
        assertEquals("https://r.example/x", metadata["url"]!!.jsonPrimitive.content)
        assertEquals("3", metadata["v"]!!.jsonPrimitive.content)
    }

    @Test
    fun scriptsEscapeLineSeparators() {
        val data = buildJsonObject { put("path", "/a\u2028b") }
        val script = BridgeCodec.emitScript("navigate", data, "https://r.example/")
        assertTrue(script.startsWith("window.__par&&window.__par.emit(\"navigate\",{"))
        assertFalse(script.contains('\u2028'))
        assertTrue(script.contains("\\u2028"))
        assertEquals("window.__par&&window.__par.receive({})", BridgeCodec.receiveScript(JsonObject(emptyMap()).toString()))
    }

    @Test
    fun originsMatchSchemeHostAndPortExactly() {
        assertEquals("https://r.example", Origins.of("https://R.example:443/path?q"))
        assertEquals("http://10.0.2.2:5006", Origins.of("http://10.0.2.2:5006/"))
        assertTrue(Origins.same("https://r.example", "https://r.example/"))
        assertTrue(Origins.same("https://r.example/recipes", "https://r.example:443"))
        assertFalse(Origins.same("https://r.example", "http://r.example"))
        assertFalse(Origins.same("https://r.example", "https://r.example:8443"))
        assertFalse(Origins.same("https://r.example", "https://evil.r.example"))
        assertFalse(Origins.same("https://r.example", "null"))
        assertFalse(Origins.same("https://r.example", null))
        assertNull(Origins.of("https://user@r.example"))
        assertNull(Origins.of("file:///etc/hosts"))
    }

    @Test
    fun userAgentAppendsTheAppToken() {
        val stock = "Mozilla/5.0 (Linux; Android 15; wv) Chrome/133.0 Mobile Safari/537.36"
        val ua = webViewUserAgent(stock, 42)
        assertEquals("$stock PickARecipeApp/42 (android; bridge 3)", ua)
        // The web side's APP_UA_PATTERN (ui/frontend/src/lib/native/app-mode.ts).
        val match = Regex("""\bPickARecipeApp/(\d+(?:\.\d+)*) \((ios|android); bridge (\d+)\)""").find(ua)
        assertNotNull(match)
        assertEquals(listOf("42", "android", "3"), match!!.groupValues.drop(1))
    }
}
