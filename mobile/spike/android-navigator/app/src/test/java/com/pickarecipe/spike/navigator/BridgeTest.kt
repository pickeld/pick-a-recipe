package com.pickarecipe.spike.navigator

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BridgeTest {
    private val origin = "http://10.0.2.2:5006"

    private fun message(id: Any? = "abc-1", metadata: String? = """{"url":"$origin/library","v":1}""") =
        """{"id":${if (id is String) JSONObject.quote(id) else id},"component":"app","event":"visitRendered","data":{"path":"/library"${metadata?.let { ",\"metadata\":$it" } ?: ""}}}"""

    @Test
    fun decodesTheReadmeEnvelope() {
        val envelope = BridgeCodec.decode(message())!!
        assertEquals("abc-1", envelope.id)
        assertEquals("app", envelope.component)
        assertEquals("visitRendered", envelope.event)
        assertEquals("/library", envelope.data.getString("path"))
        assertFalse(envelope.isProbe)
        assertTrue(BridgeCodec.decode(message(id = "probe-main"))!!.isProbe)
    }

    @Test
    fun rejectsMalformedMessages() {
        assertNull(BridgeCodec.decode(null))
        assertNull(BridgeCodec.decode("not json"))
        assertNull(BridgeCodec.decode("[1,2]"))
        assertNull(BridgeCodec.decode(message(id = 7)))
        assertNull(BridgeCodec.decode(message(id = "")))
        assertNull(BridgeCodec.decode(message(metadata = null)))
        assertNull(BridgeCodec.decode(message(metadata = """{"v":1}""")))
        assertNull(BridgeCodec.decode(message(metadata = """{"url":"x","v":0}""")))
        assertNull(BridgeCodec.decode(message(metadata = """{"url":"x","v":1.5}""")))
        assertNull(BridgeCodec.decode("""{"id":"a","component":"app","event":"x","data":"y"}"""))
        assertNotNull(BridgeCodec.decode(message(metadata = """{"url":"x","v":2}""")))
    }

    @Test
    fun replyEchoesIdComponentAndEvent() {
        val request = BridgeCodec.decode(message())!!
        val reply = BridgeCodec.reply(request, JSONObject().put("ok", true), "$origin/library")
        assertEquals("abc-1", reply.getString("id"))
        assertEquals("app", reply.getString("component"))
        assertEquals("visitRendered", reply.getString("event"))
        assertTrue(reply.getJSONObject("data").getBoolean("ok"))
        val metadata = reply.getJSONObject("data").getJSONObject("metadata")
        assertEquals("$origin/library", metadata.getString("url"))
        assertEquals(1, metadata.getInt("v"))
        assertTrue(BridgeCodec.receiveScript(reply).startsWith("window.__par&&window.__par.receive({"))
    }

    @Test
    fun emitScriptCarriesMetadataAndEscapesLineTerminators() {
        val script = BridgeCodec.emitScript("navigate", JSONObject().put("path", "/library/a\u2028b").put("action", "replace"), "$origin/")
        assertTrue(script, script.startsWith("window.__par&&window.__par.emit(\"navigate\",{"))
        assertFalse(script.contains('\u2028'))
        assertTrue(script.contains("\\u2028"))
        val json = JSONObject(script.substringAfter("\"navigate\",").removeSuffix(")"))
        assertEquals("replace", json.getString("action"))
        assertEquals(1, json.getJSONObject("metadata").getInt("v"))
    }

    @Test
    fun originMustMatchSchemeHostAndPortExactly() {
        assertTrue(Origins.same(origin, "http://10.0.2.2:5006"))
        assertTrue(Origins.same(origin, "HTTP://10.0.2.2:5006/"))
        assertFalse(Origins.same(origin, "http://10.0.2.2:5007"))
        assertFalse(Origins.same(origin, "https://10.0.2.2:5006"))
        assertFalse(Origins.same(origin, "http://10.0.2.2"))
        assertFalse(Origins.same(origin, "http://10.0.2.20:5006"))
        assertFalse(Origins.same(origin, "http://10.0.2.2:5006.evil.test"))
        assertFalse(Origins.same(origin, "http://user@10.0.2.2:5006"))
        assertFalse(Origins.same(origin, "null"))
        assertFalse(Origins.same(origin, null))
        assertFalse(Origins.same(origin, "http://10.0.2.2:5006/library"))
    }

    @Test
    fun originsDropDefaultPortsAndPaths() {
        assertEquals("http://h", Origins.of("http://h:80/x?y"))
        assertEquals("https://h", Origins.of("https://H:443"))
        assertEquals("http://10.0.2.2:5006", Origins.of("http://10.0.2.2:5006/library/abc"))
        assertNull(Origins.of("chrome://crash"))
        assertNull(Origins.of("file:///sdcard/x"))
        assertNull(Origins.normalize("http://h/path"))
        assertEquals("http://h:5006", Origins.normalize("http://h:5006/"))
    }
}
