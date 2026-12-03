package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DownloadRulesTest {
    private val json = "{\"a\":1}".toByteArray()

    @Test
    fun contentDispositionPrefersTheUtf8Name() {
        assertEquals("מתכון.json", DownloadRules.contentDispositionName("attachment; filename=\"recipe.json\"; filename*=UTF-8''%D7%9E%D7%AA%D7%9B%D7%95%D7%9F.json"))
        assertEquals("pasta salad.json", DownloadRules.contentDispositionName("attachment; filename=\"pasta salad.json\""))
        assertEquals("a\"b.json", DownloadRules.contentDispositionName("attachment; filename=\"a\\\"b.json\""))
        assertEquals("plan.ics", DownloadRules.contentDispositionName("attachment; filename=plan.ics"))
        assertEquals("a+b.txt", DownloadRules.contentDispositionName("attachment; filename*=utf-8''a+b.txt"))
        assertNull(DownloadRules.contentDispositionName("inline"))
        assertNull(DownloadRules.contentDispositionName(null))
    }

    @Test
    fun urlNameIsTheDecodedLastSegment() {
        assertEquals("export", DownloadRules.urlName("https://h/api/kitchen/recipes/1/export?x=1#y"))
        assertEquals("my plan.ics", DownloadRules.urlName("https://h/plan/my%20plan.ics"))
        assertNull(DownloadRules.urlName("https://h/"))
        assertNull(DownloadRules.urlName("https://h"))
    }

    @Test
    fun sanitizeStripsPathsReservedAndBidiCharacters() {
        assertEquals("passwd", DownloadRules.sanitize("../../etc/passwd", null))
        assertEquals("evil.txt", DownloadRules.sanitize("C:\\Users\\evil.txt", null))
        assertEquals("abc.json", DownloadRules.sanitize("a<b>c|.json", null))
        assertEquals("recipeexe.doc", DownloadRules.sanitize("recipe\u202Eexe.doc", null))
        assertEquals("tab.txt", DownloadRules.sanitize("t\u0000a\nb.txt", null))
        assertEquals("hidden.json", DownloadRules.sanitize("...hidden.json", null))
        assertEquals("מתכון.json", DownloadRules.sanitize("מתכון.json", "application/json"))
    }

    @Test
    fun sanitizeAddsAnExtensionFromTheMimeType() {
        assertEquals("export.json", DownloadRules.sanitize("export", "application/json; charset=utf-8"))
        assertEquals("plan.ics", DownloadRules.sanitize("plan", "text/calendar"))
        assertEquals("download.json", DownloadRules.sanitize("", "application/json"))
        assertEquals("download", DownloadRules.sanitize(null, null))
        assertEquals("settings-20261203.json", DownloadRules.sanitize("settings-20261203.json", "text/plain"))
        assertEquals("x.yaml", DownloadRules.sanitize("x", "application/yaml") { if (it == "application/yaml") "yaml" else null })
    }

    @Test
    fun sanitizeCapsTheLengthAndKeepsTheExtension() {
        val name = DownloadRules.sanitize("a".repeat(300) + ".json", null)
        assertEquals(120, name.length)
        assertEquals(".json", name.takeLast(5))
    }

    @Test
    fun dataUrlsDecode() {
        val (mime, bytes) = DownloadRules.decodeDataUrl("data:application/json;base64,eyJhIjoxfQ==")!!
        assertEquals("application/json", mime)
        assertArrayEquals(json, bytes)
        val (plainMime, plain) = DownloadRules.decodeDataUrl("data:,hello%20world")!!
        assertEquals("text/plain", plainMime)
        assertEquals("hello world", String(plain))
        assertNull(DownloadRules.decodeDataUrl("data:text/plain;base64"))
        assertNull(DownloadRules.decodeDataUrl("blob:https://h/1"))
    }

    @Test
    fun percentEscapedDataUrlsDecodeToTheExactBytes() {
        val (_, binary) = DownloadRules.decodeDataUrl("data:application/octet-stream,%FF%00%80a")!!
        assertArrayEquals(byteArrayOf(0xFF.toByte(), 0, 0x80.toByte(), 'a'.code.toByte()), binary)
        val (_, hebrew) = DownloadRules.decodeDataUrl("data:text/plain,%D7%9E+ש")!!
        assertEquals("מ+ש", String(hebrew, Charsets.UTF_8))
        val (_, escaped64) = DownloadRules.decodeDataUrl("data:application/json;base64,eyJhIjoxfQ%3D%3D")!!
        assertArrayEquals(json, escaped64)
        assertNull(DownloadRules.decodeDataUrl("data:,bad%G1"))
        assertNull(DownloadRules.decodeDataUrl("data:,cut%4"))
    }

    @Test
    fun base64AllowsOnlyAsciiWhitespaceBesidesItsAlphabet() {
        assertArrayEquals(json, DownloadRules.decodeDataUrl("data:application/json;base64,eyJh%20IjoxfQ==%0D%0A")!!.second)
        assertArrayEquals(json, DownloadRules.decodeInline("eyJh\tIjox\nfQ==", 100))
        assertArrayEquals(json, DownloadRules.decodeInline("eyJhIjoxfQ", 100)) // padding is optional
        // The MIME decoder skipped all of these.
        assertNull(DownloadRules.decodeDataUrl("data:application/json;base64,eyJh!!IjoxfQ=="))
        assertNull(DownloadRules.decodeInline("eyJh*IjoxfQ==", 100))
        assertNull(DownloadRules.decodeInline("eyJh\u00A0IjoxfQ==", 100))
        assertNull(DownloadRules.decodeInline("eyJhIjoxfQ=", 100))
        assertNull(DownloadRules.decodeInline("eyJhIjoxfQ==eA==", 100))
    }

    @Test
    fun dataUrlsAreCappedOnDecodedBytes() {
        val base64 = "data:application/octet-stream;base64," + "AAAA".repeat(10) // 30 bytes
        assertNotNull(DownloadRules.decodeDataUrl(base64, maxBytes = 32))
        assertNull(DownloadRules.decodeDataUrl(base64, maxBytes = 16))
        val plain = "data:text/plain," + "a".repeat(40)
        assertNotNull(DownloadRules.decodeDataUrl(plain, maxBytes = 40))
        assertNull(DownloadRules.decodeDataUrl(plain, maxBytes = 39))
        assertEquals(25 * 1024 * 1024, DownloadRules.MAX_DATA_BYTES)
    }

    @Test
    fun escapingAndWhitespaceDoNotCountAgainstTheCap() {
        // Three characters per byte: 40 bytes in a 120-character payload.
        val escaped = "data:application/octet-stream," + "%FF".repeat(40)
        assertEquals(40, DownloadRules.decodeDataUrl(escaped, maxBytes = 40)!!.second.size)
        assertNull(DownloadRules.decodeDataUrl(escaped, maxBytes = 39))
        val escaped64 = "data:application/octet-stream;base64," + "%41%41%41%41".repeat(10) // 30 bytes
        assertEquals(30, DownloadRules.decodeDataUrl(escaped64, maxBytes = 30)!!.second.size)
        assertNull(DownloadRules.decodeDataUrl(escaped64, maxBytes = 29))
        val spaced64 = "data:application/json;base64,eyJh" + "%20".repeat(500) + "IjoxfQ=="
        assertArrayEquals(json, DownloadRules.decodeDataUrl(spaced64, maxBytes = json.size)!!.second)
        assertNull(DownloadRules.decodeDataUrl("data:application/json;base64,eyJhIjoxfQ===", maxBytes = 100))
    }

    @Test
    fun theFragmentIsNotPartOfTheFile() {
        assertEquals("hello", String(DownloadRules.decodeDataUrl("data:text/plain,hello#top")!!.second))
        assertArrayEquals(json, DownloadRules.decodeDataUrl("data:application/json;base64,eyJhIjoxfQ==#x")!!.second)
        assertEquals("a#b", String(DownloadRules.decodeDataUrl("data:text/plain,a%23b")!!.second))
        assertNull(DownloadRules.decodeDataUrl("data:text/plain#x,hello"))
    }

    @Test
    fun percentDecodeKeepsPlusAndRejectsBadEscapes() {
        assertArrayEquals("a+b c".toByteArray(), DownloadRules.percentDecode("a+b%20c"))
        assertArrayEquals(byteArrayOf(0xC3.toByte(), 0x28), DownloadRules.percentDecode("%c3%28"))
        assertArrayEquals(ByteArray(0), DownloadRules.percentDecode(""))
        assertNull(DownloadRules.percentDecode("%"))
        assertNull(DownloadRules.percentDecode("%zz"))
    }

    @Test
    fun inlinePayloadsAreBoundedBeforeAndAfterDecoding() {
        assertArrayEquals(json, DownloadRules.decodeInline("eyJhIjoxfQ==", 100))
        assertNull(DownloadRules.decodeInline("eyJhIjoxfQ==", 6))
        assertNull(DownloadRules.decodeInline("A".repeat(1000), 100))
    }

    @Test
    fun cookiesGoOnlyToTheServersExactOrigin() {
        val server = "https://recipes.example"
        assertTrue(DownloadRules.sendsCookies(server, "https://recipes.example/api/export"))
        assertTrue(DownloadRules.sendsCookies(server, "https://RECIPES.example:443/x"))
        assertFalse(DownloadRules.sendsCookies(server, "http://recipes.example/x"))
        assertFalse(DownloadRules.sendsCookies(server, "https://recipes.example:8443/x"))
        assertFalse(DownloadRules.sendsCookies(server, "https://cdn.recipes.example/x"))
        assertFalse(DownloadRules.sendsCookies(server, "https://recipes.example.evil/x"))
        assertFalse(DownloadRules.sendsCookies(server, "https://user@recipes.example/x"))
        assertFalse(DownloadRules.sendsCookies(null, "https://recipes.example/x"))
    }

    @Test
    fun aDownloadWithCookiesNeverRedirectsToAnotherOrigin() {
        val server = "https://recipes.example"
        assertTrue(DownloadRules.redirectAllowed(server, carriesCookies = true, next = "https://recipes.example/files/1"))
        assertFalse(DownloadRules.redirectAllowed(server, carriesCookies = true, next = "https://evil.example/steal"))
        assertFalse(DownloadRules.redirectAllowed(server, carriesCookies = true, next = "http://recipes.example/files/1"))
        assertFalse(DownloadRules.redirectAllowed(server, carriesCookies = true, next = "https://recipes.example:444/files/1"))
        // A cookieless download may go anywhere over http(s), still without cookies.
        assertTrue(DownloadRules.redirectAllowed(server, carriesCookies = false, next = "https://cdn.example/f"))
        assertFalse(DownloadRules.redirectAllowed(server, carriesCookies = false, next = "file:///etc/passwd"))
        assertFalse(DownloadRules.redirectAllowed(server, carriesCookies = false, next = "ftp://cdn.example/f"))
    }

    @Test
    fun effectiveMimeFallsBackToTheExtension() {
        assertEquals("application/json", DownloadRules.effectiveMime("application/json; charset=utf-8", "x.json"))
        assertEquals("text/calendar", DownloadRules.effectiveMime("application/octet-stream", "plan.ics"))
        assertEquals("text/calendar", DownloadRules.effectiveMime(null, "plan.ics"))
        assertEquals("application/octet-stream", DownloadRules.effectiveMime("application/octet-stream", "r.paprikarecipes"))
        assertEquals("application/octet-stream", DownloadRules.effectiveMime(null, "noext"))
    }

    @Test
    fun aSaveThatOutlivesItsActivityIsShownByTheNextOne() {
        val relay = OutcomeRelay<String>()
        val first = mutableListOf<String>()
        val second = mutableListOf<String>()
        val showFirst: (String) -> Unit = { first += it }
        val showSecond: (String) -> Unit = { second += it }
        relay.attach(A, showFirst)
        relay.offer(A, "saved a.json")
        // Recreated: the save accepted by the first activity ends while none is started.
        relay.detach(showFirst)
        relay.offer(A, "saved b.json")
        assertEquals(listOf("saved a.json"), first)
        relay.attach(A, showSecond)
        assertEquals(listOf("saved b.json"), second)
    }

    @Test
    fun anActivityStoppingLateDoesNotDetachTheNextOne() {
        val relay = OutcomeRelay<String>(keep = 2)
        val shown = mutableListOf<String>()
        val old: (String) -> Unit = { shown += "old:$it" }
        val new: (String) -> Unit = { shown += "new:$it" }
        relay.attach(A, old)
        relay.attach(A, new) // the next activity starts before the old one stops
        relay.detach(old)
        relay.offer(A, "x")
        assertEquals(listOf("new:x"), shown)
        relay.detach(new)
        listOf("1", "2", "3").forEach { relay.offer(A, it) }
        relay.attach(A, new)
        assertEquals(listOf("new:x", "new:2", "new:3"), shown)
    }

    @Test
    fun aResultNeverReachesAnotherAccountsShell() {
        val relay = OutcomeRelay<String>()
        val shown = mutableListOf<String>()
        val a: (String) -> Unit = { shown += "a:$it" }
        val b: (String) -> Unit = { shown += "b:$it" }
        relay.attach(B, b)
        // A's export finishes after B's shell opened, attached or not.
        relay.offer(A, "a-export.json")
        relay.detach(b)
        relay.offer(A, "a-late.json")
        relay.attach(B, b)
        relay.offer(B, "b.json")
        relay.detach(b)
        relay.offer(A, "a-later.json")
        relay.attach(A, a)
        assertEquals(listOf("b:b.json", "a:a-later.json"), shown)
    }

    private companion object {
        const val A = "p_SYNTHETIC-a"
        const val B = "p_SYNTHETIC-b"
    }
}
