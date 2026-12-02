package com.pickarecipe.spike.hotwire

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ParProtocolTest {
    private val origin = "http://10.0.2.2:5006"

    private fun message(event: String = "visitStarted", data: String = """{"path":"/library","metadata":{"url":"http://10.0.2.2:5006/library","v":1}}""") =
        """{"id":"abc-1","component":"app","event":"$event","data":$data}"""

    @Test
    fun decodesWebEvents() {
        val decoded = ParProtocol.decode(message()) as ParProtocol.Decoded.Ok
        assertEquals("abc-1", decoded.envelope.id)
        assertEquals("visitStarted", decoded.envelope.event)
        assertEquals("/library", decoded.envelope.path)
        assertEquals("http://10.0.2.2:5006/library", decoded.envelope.url)
        assertEquals(1, decoded.envelope.v)

        val overlay = ParProtocol.decode(message("overlayState", """{"open":true,"metadata":{"url":"u","v":1}}""")) as ParProtocol.Decoded.Ok
        assertEquals(true, overlay.envelope.open)
    }

    @Test
    fun rejectsEnvelopesOffContract() {
        fun reason(raw: String?) = (ParProtocol.decode(raw) as ParProtocol.Decoded.Rejected).reason
        assertEquals("not-json-object", reason(null))
        assertEquals("not-json-object", reason("not json"))
        assertEquals("not-json-object", reason("[1]"))
        assertEquals("id", reason("""{"component":"app","event":"visitStarted","data":{}}"""))
        assertEquals("id", reason("""{"id":7,"component":"app","event":"visitStarted","data":{}}"""))
        assertEquals("component", reason(message().replace("\"app\"", "\"page\"")))
        assertEquals("event", reason(message("navigate")))
        assertEquals("data", reason("""{"id":"x","component":"app","event":"visitStarted","data":[]}"""))
        assertEquals("metadata", reason(message(data = """{"path":"/"}""")))
        assertEquals("metadata.url", reason(message(data = """{"metadata":{"v":1}}""")))
        assertEquals("metadata.v", reason(message(data = """{"metadata":{"url":"u","v":"1"}}""")))
        // A rejected message still reports its id, so probes are counted either way.
        assertEquals("x", ParProtocol.decode("""{"id":"x","component":"page"}""").id)
    }

    @Test
    fun overlayOpenMustBeABoolean() {
        val decoded = ParProtocol.decode(message("overlayState", """{"open":"true","metadata":{"url":"u","v":1}}""")) as ParProtocol.Decoded.Ok
        assertNull(decoded.envelope.open)
    }

    @Test
    fun emitScriptCarriesMetadataAndEscapes() {
        val script = ParProtocol.emitScript("back", "http://10.0.2.2:5006/library/a\"b")
        assertTrue(script.startsWith("window.__par&&window.__par.emit(\"back\","))
        val payload = Json.parseToJsonElement(script.substringAfter("\"back\",").removeSuffix(");")).jsonObject
        val metadata = payload["metadata"] as JsonObject
        assertEquals(JsonPrimitive("http://10.0.2.2:5006/library/a\"b"), metadata["url"])
        assertEquals(JsonPrimitive(1), metadata["v"])
    }

    @Test(expected = IllegalArgumentException::class)
    fun emitScriptRefusesWebEvents() {
        ParProtocol.emitScript("visitStarted", origin)
    }

    @Test
    fun trustsOnlyTheMainFrameOfTheExactOrigin() {
        assertTrue(ParProtocol.isTrustedSource("http://10.0.2.2:5006", origin, isMainFrame = true))
        assertTrue(ParProtocol.isTrustedSource("HTTP://10.0.2.2:5006/", origin, isMainFrame = true))
        assertFalse(ParProtocol.isTrustedSource("http://10.0.2.2:5006", origin, isMainFrame = false))
        assertFalse(ParProtocol.isTrustedSource("http://10.0.2.2:5007", origin, isMainFrame = true))
        assertFalse(ParProtocol.isTrustedSource("https://10.0.2.2:5006", origin, isMainFrame = true))
        assertFalse(ParProtocol.isTrustedSource("http://10.0.2.2", origin, isMainFrame = true))
        assertFalse(ParProtocol.isTrustedSource("http://10.0.2.20:5006", origin, isMainFrame = true))
        assertFalse(ParProtocol.isTrustedSource("http://evil@10.0.2.2:5006", origin, isMainFrame = true))
        assertFalse(ParProtocol.isTrustedSource("http://10.0.2.2:5006/x", origin, isMainFrame = true))
        assertFalse(ParProtocol.isTrustedSource("null", origin, isMainFrame = true))
        assertFalse(ParProtocol.isTrustedSource(null, origin, isMainFrame = true))
        assertTrue(ParProtocol.isTrustedSource("https://example.com", "https://example.com:443", isMainFrame = true))
    }

    @Test
    fun originRuleIsABareOrigin() {
        assertEquals("http://10.0.2.2:5006", ParProtocol.originRule("http://10.0.2.2:5006"))
        assertEquals("http://10.0.2.2:5006", ParProtocol.originRule("HTTP://10.0.2.2:5006/"))
        assertEquals("https://example.com", ParProtocol.originRule("https://example.com"))
        assertNull(ParProtocol.originRule("http://10.0.2.2:5006/library"))
        assertNull(ParProtocol.originRule("http://10.0.2.2:5006?x=1"))
        assertNull(ParProtocol.originRule("file:///sdcard"))
        assertNull(ParProtocol.originRule("javascript:alert(1)"))
    }

    @Test
    fun userAgentAppendsTheSuffixAfterTheStockUa() {
        val stock = "Mozilla/5.0 (Linux; Android 15; sdk_gphone64_x86_64 Build/AE3A.240806.005; wv) AppleWebKit/537.36 " +
            "(KHTML, like Gecko) Version/4.0 Chrome/131.0.6778.200 Mobile Safari/537.36"
        val ua = ParProtocol.userAgent("$stock ", "1")
        assertEquals("$stock PickARecipeApp/1 (android; bridge 1)", ua)
        // The harness's pattern and the web's APP_UA_PATTERN (ui/frontend/src/lib/native/app-mode.ts).
        val harness = Regex("^Mozilla/5\\.0 .*Chrome/[0-9.]+.* PickARecipeApp/[0-9]+(\\.[0-9]+)* \\(android; bridge [0-9]+\\)$")
        val web = Regex("\\bPickARecipeApp/(\\d+(?:\\.\\d+)*) \\((ios|android); bridge (\\d+)\\)")
        assertTrue(harness.matches(ua))
        assertEquals(listOf("1", "android", "1"), web.find(ua)!!.groupValues.drop(1))
    }

    @Test(expected = IllegalArgumentException::class)
    fun userAgentRefusesANonNumericBuild() {
        ParProtocol.userAgent("Mozilla/5.0", "1.0-spike")
    }

    @Test
    fun pathsAndServerPrefixes() {
        assertEquals("/library/abc", ParProtocol.pathOf("http://10.0.2.2:5006/library/abc?x=1#y"))
        assertEquals("/", ParProtocol.pathOf("http://10.0.2.2:5006"))
        assertEquals("/library/abc", ParProtocol.pathOf("/library/abc?q"))
        for (path in listOf("/api", "/api/me", "/auth/local/login", "/logout", "/socket.io/x")) assertTrue(path, ParProtocol.isNeverInWebView(path))
        for (path in listOf("/", "/apiary", "/library", "/authors", "/logouts")) assertFalse(path, ParProtocol.isNeverInWebView(path))
        assertEquals("http://h/?par_locale=he", ParProtocol.withLocale("http://h/", "he"))
        assertEquals("http://h/x?a=1&par_locale=en", ParProtocol.withLocale("http://h/x?a=1", "en"))
    }
}
