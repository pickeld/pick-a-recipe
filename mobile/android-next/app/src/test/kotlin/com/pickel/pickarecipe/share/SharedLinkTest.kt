package com.pickel.pickarecipe.share

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class SharedLinkTest {
    private fun found(url: String) = SharedLink.Found(url)

    @Test
    fun `a bare link`() = assertEquals(found("https://example.com/r/1"), parseSharedLink("https://example.com/r/1", null))

    @Test
    fun `a link inside mixed text`() = assertEquals(
        found("https://www.tiktok.com/@chef/video/123?lang=en"),
        parseSharedLink("Check out this recipe! https://www.tiktok.com/@chef/video/123?lang=en so good", null),
    )

    @Test
    fun `text wins over the subject`() = assertEquals(
        found("https://text.example/p"),
        parseSharedLink("Pasta night https://text.example/p", "Title https://subject.example/t"),
    )

    @Test
    fun `the subject when the text has no link`() = assertEquals(
        found("https://subject.example/t"),
        parseSharedLink("Grandma's soup", "Soup https://subject.example/t"),
    )

    @Test
    fun `a subject and text pair with only a title in the subject`() = assertEquals(
        found("https://youtu.be/abc123"),
        parseSharedLink("https://youtu.be/abc123", "Best shakshuka ever"),
    )

    @Test
    fun `the first of several links`() = assertEquals(
        found("https://a.example/one"),
        parseSharedLink("https://a.example/one and https://b.example/two\nhttps://c.example/three", null),
    )

    @Test
    fun `no link`() {
        assertEquals(SharedLink.None, parseSharedLink("just some words", "a title"))
        assertEquals(SharedLink.None, parseSharedLink(null, null))
        assertEquals(SharedLink.None, parseSharedLink("", ""))
        assertEquals(SharedLink.None, parseSharedLink("example.com/recipe www.example.com", null))
    }

    @Test
    fun `other schemes are not links`() =
        assertEquals(SharedLink.None, parseSharedLink("ftp://example.com/x javascript:alert(1) file:///etc/passwd", null))

    @Test
    fun `trailing punctuation and unopened brackets are dropped`() {
        assertEquals(found("https://example.com/r"), parseSharedLink("See https://example.com/r.", null))
        assertEquals(found("https://example.com/r"), parseSharedLink("(https://example.com/r)", null))
        assertEquals(found("https://example.com/r"), parseSharedLink("\"https://example.com/r\"", null))
        assertEquals(found("https://example.com/r"), parseSharedLink("Yum https://example.com/r!!", null))
        assertEquals(found("https://example.com/r"), parseSharedLink("https://example.com/r…", null))
    }

    @Test
    fun `balanced brackets stay`() {
        val url = "https://en.wikipedia.org/wiki/Curry_(dish)"
        assertEquals(found(url), parseSharedLink("Read $url.", null))
    }

    @Test
    fun `links the server refuses are skipped`() = assertEquals(
        found("https://good.example/ok"),
        parseSharedLink(
            "http://localhost/admin http://box.local/x https://u:p@example.com/x https://example.com:8443/x https://good.example/ok",
            null,
        ),
    )

    @Test
    fun `scheme case is ignored`() = assertEquals(found("HTTPS://Example.com/R"), parseSharedLink("HTTPS://Example.com/R", null))

    @Test
    fun `a link in a Hebrew caption`() = assertEquals(
        found("https://example.co.il/מתכון"),
        parseSharedLink("מתכון מעולה: https://example.co.il/מתכון", null),
    )

    @Test
    fun `only the first 8 KiB of a text is scanned`() {
        assertEquals(SharedLink.None, parseSharedLink("x".repeat(MAX_SHARED_CHARS) + " https://late.example/r", null))
        assertEquals(
            found("https://early.example/r"),
            parseSharedLink("x".repeat(100) + " https://early.example/r " + "y".repeat(1_000_000), null),
        )
    }

    @Test
    fun `an over-long text still falls through to the subject`() = assertEquals(
        found("https://subject.example/t"),
        parseSharedLink("x".repeat(MAX_SHARED_CHARS * 4), "https://subject.example/t"),
    )

    @Test
    fun `an over-long link is skipped`() {
        val long = "https://example.com/" + "a".repeat(MAX_URL_CHARS)
        assertEquals(SharedLink.None, parseSharedLink(long, null))
        assertEquals(found("https://short.example/r"), parseSharedLink("$long https://short.example/r", null))
    }

    @Test
    fun `a private IP literal is skipped for the next link`() = assertEquals(
        found("https://example.com/r"),
        parseSharedLink("http://10.0.0.1/x https://example.com/r", null),
    )

    @Test
    fun `non-global IPv4 literals are skipped`() {
        for (ip in listOf(
            "0.0.0.0", "10.1.2.3", "100.64.0.1", "100.127.255.254", "127.0.0.1", "169.254.169.254", "172.16.0.1",
            "172.31.255.255", "192.0.2.1", "192.168.1.1", "198.18.0.1", "198.51.100.7", "203.0.113.9", "224.0.0.1",
            "240.0.0.1", "255.255.255.255",
        )) {
            assertEquals(ip, SharedLink.None, parseSharedLink("http://$ip/x", null))
        }
    }

    @Test
    fun `non-global IPv6 literals are skipped`() {
        for (ip in listOf("::1", "::", "fc00::1", "fd12:3456::1", "fe80::1", "ff02::1", "2001:db8::1", "::ffff:10.0.0.1", "::ffff:127.0.0.1")) {
            assertEquals(ip, SharedLink.None, parseSharedLink("http://[$ip]/x", null))
        }
    }

    @Test
    fun `public IP literals are links`() {
        assertEquals(found("http://8.8.8.8/x"), parseSharedLink("http://8.8.8.8/x", null))
        assertEquals(found("http://100.128.0.1/x"), parseSharedLink("http://100.128.0.1/x", null))
        assertEquals(found("http://172.32.0.1/x"), parseSharedLink("http://172.32.0.1/x", null))
        assertEquals(found("http://[2606:4700::1111]/x"), parseSharedLink("http://[2606:4700::1111]/x", null))
    }

    @Test
    fun `only literals are checked, never names`() {
        assertTrue(isNonGlobalIpLiteral("10.0.0.1"))
        assertTrue(isNonGlobalIpLiteral("[::1]"))
        assertFalse(isNonGlobalIpLiteral("10.example.com"))
        assertFalse(isNonGlobalIpLiteral("8.8.8.8"))
        assertFalse(isNonGlobalIpLiteral("1.2.3.4.5"))
    }
}
