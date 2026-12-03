package com.pickel.pickarecipe.share

import org.junit.Assert.assertEquals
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
}
