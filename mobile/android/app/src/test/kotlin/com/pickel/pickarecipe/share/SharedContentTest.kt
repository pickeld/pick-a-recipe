package com.pickel.pickarecipe.share

import android.content.Intent
import org.junit.Assert.assertEquals
import org.junit.Test

private const val OWN = "com.pickel.pickarecipe"

class SharedContentTest {
    private val types = mutableMapOf<String, String?>()

    private fun uri(n: Int) = "content://media/external/images/$n"

    private fun parse(
        action: String = Intent.ACTION_SEND,
        type: String? = "image/*",
        streams: List<String> = emptyList(),
        clip: List<String> = emptyList(),
        text: String? = null,
    ) = parseShare(action, type, text, null, streams, clip, OWN) { types[it] }

    private fun images(vararg n: Int) = n.map(::uri).onEach { types[it] = "image/jpeg" }

    @Test
    fun `a single photo`() = assertEquals(Shared.Photos(listOf(uri(1))), parse(streams = images(1)))

    @Test
    fun `several photos keep their order`() = assertEquals(
        Shared.Photos(listOf(uri(3), uri(1), uri(2))),
        parse(Intent.ACTION_SEND_MULTIPLE, streams = images(3, 1, 2)),
    )

    @Test
    fun `ClipData is read when EXTRA_STREAM is empty`() = assertEquals(
        Shared.Photos(listOf(uri(1), uri(2))),
        parse(Intent.ACTION_SEND_MULTIPLE, clip = images(1, 2)),
    )

    @Test
    fun `EXTRA_STREAM wins over ClipData, and a repeated URI counts once`() {
        val both = images(1, 2)
        assertEquals(Shared.Photos(listOf(uri(1))), parse(streams = listOf(both[0], both[0]), clip = both))
    }

    @Test
    fun `more than eight photos keep the first eight and the count`() {
        val all = images(*IntArray(12) { it + 1 })
        assertEquals(Shared.Photos(all.take(MAX_PHOTOS), 12), parse(Intent.ACTION_SEND_MULTIPLE, streams = all))
    }

    @Test
    fun `one PDF`() {
        types["content://docs/r.pdf"] = "application/pdf"
        assertEquals(Shared.Pdf("content://docs/r.pdf"), parse(type = "application/pdf", streams = listOf("content://docs/r.pdf")))
    }

    @Test
    fun `the provider's type wins over the declared one`() {
        types["content://docs/x"] = "video/mp4"
        assertEquals(Shared.Unsupported, parse(type = "image/png", streams = listOf("content://docs/x")))
        types["content://docs/y"] = "image/png"
        assertEquals(Shared.Photos(listOf("content://docs/y")), parse(type = "application/pdf", streams = listOf("content://docs/y")))
    }

    @Test
    fun `the declared type is used when the provider names none`() =
        assertEquals(Shared.Pdf("content://docs/z"), parse(type = "application/pdf", streams = listOf("content://docs/z")))

    @Test
    fun `photos mixed with a PDF, two PDFs, or other types are unsupported`() {
        types["content://docs/a.pdf"] = "application/pdf"
        types["content://docs/b.pdf"] = "application/pdf"
        types["content://docs/c.zip"] = "application/zip"
        val multiple = Intent.ACTION_SEND_MULTIPLE
        assertEquals(Shared.Unsupported, parse(multiple, "*/*", images(1) + "content://docs/a.pdf"))
        assertEquals(Shared.Unsupported, parse(multiple, "application/pdf", listOf("content://docs/a.pdf", "content://docs/b.pdf")))
        assertEquals(Shared.Unsupported, parse(type = "application/zip", streams = listOf("content://docs/c.zip")))
        assertEquals(Shared.Unsupported, parse(type = null, streams = listOf("content://docs/unknown")))
    }

    @Test
    fun `a file share without a stream is unsupported`() = assertEquals(Shared.Unsupported, parse())

    @Test
    fun `file URIs and this app's own providers are never read`() {
        types["file:///data/data/$OWN/files/session"] = "image/png"
        types["content://$OWN.files/x"] = "image/png"
        types["content://$OWN/x"] = "image/png"
        assertEquals(Shared.Unsupported, parse(streams = listOf("file:///data/data/$OWN/files/session")))
        assertEquals(Shared.Unsupported, parse(streams = listOf("content://$OWN.files/x")))
        assertEquals(Shared.Unsupported, parse(streams = listOf("content://$OWN/x")))
        assertEquals(Shared.Unsupported, parse(Intent.ACTION_SEND_MULTIPLE, streams = images(1) + "content://$OWN.files/x"))
    }

    @Test
    fun `a text share imports its link and ignores a preview image`() = assertEquals(
        Shared.Link("https://example.com/r"),
        parse(type = "text/plain", text = "Try https://example.com/r", clip = images(1)),
    )

    @Test
    fun `a text share without a link has nothing to import`() =
        assertEquals(Shared.None, parse(type = "text/plain", text = "just words"))

    @Test
    fun `other actions bring nothing`() =
        assertEquals(Shared.None, parse(Intent.ACTION_VIEW, streams = images(1)))
}
