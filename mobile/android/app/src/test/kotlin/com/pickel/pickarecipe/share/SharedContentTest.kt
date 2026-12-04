package com.pickel.pickarecipe.share

import android.content.Intent
import org.junit.Assert.assertEquals
import org.junit.Test

private const val OWN = "com.pickel.pickarecipe"

class SharedContentTest {
    private val types = mutableMapOf<String, String?>()
    private val typed = mutableListOf<String>()
    private var own: (String) -> Boolean = { false }

    private fun uri(n: Int) = "content://media/external/images/$n"

    private fun parse(
        action: String = Intent.ACTION_SEND,
        type: String? = "image/*",
        streams: List<String> = emptyList(),
        clip: List<String> = emptyList(),
        text: String? = null,
    ) = parseShare(action, type, text, null, streams, clip, OWN, own) { typed += it; types[it] }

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
        types["content://docs/x"] = "application/zip"
        assertEquals(Shared.Unsupported, parse(type = "image/png", streams = listOf("content://docs/x")))
        types["content://docs/v"] = "video/mp4"
        assertEquals(Shared.Video("content://docs/v"), parse(type = "image/png", streams = listOf("content://docs/v")))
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
    fun `one video keeps the shared caption and subject`() {
        val uri = "content://com.whatsapp.provider.media/item/1"
        types[uri] = "video/mp4"
        assertEquals(
            Shared.Video(uri, text = "Recipe: https://example.com/r", title = "Pasta"),
            parseShare(Intent.ACTION_SEND, "video/*", " Recipe: https://example.com/r ", "Pasta", listOf(uri), emptyList(), OWN, own) { types[it] },
        )
        assertEquals(Shared.Video(uri), parse(type = "video/mp4", streams = listOf(uri), text = "  "))
    }

    @Test
    fun `several videos, or a video among photos, are refused rather than half-imported`() {
        val videos = listOf("content://media/v/1", "content://media/v/2").onEach { types[it] = "video/mp4" }
        assertEquals(Shared.Unsupported, parse(Intent.ACTION_SEND_MULTIPLE, "video/*", videos))
        assertEquals(Shared.Unsupported, parse(Intent.ACTION_SEND_MULTIPLE, "video/*", videos.take(1)))
        assertEquals(Shared.Unsupported, parse(Intent.ACTION_SEND_MULTIPLE, "*/*", videos.take(1) + images(1)))
        assertEquals(Shared.Unsupported, parse(type = "video/*", streams = videos))
    }

    @Test
    fun `a video from this app's own provider or a file URI is never read`() {
        listOf("content://$OWN.files/v.mp4", "content://com%2Epickel%2Epickarecipe.files/v.mp4", "file:///sdcard/v.mp4").forEach {
            types[it] = "video/mp4"
            assertEquals(it, Shared.Unsupported, parse(type = "video/mp4", streams = listOf(it)))
        }
        own = { true }
        types["content://media/v/9"] = "video/mp4"
        assertEquals(Shared.Unsupported, parse(type = "video/mp4", streams = listOf("content://media/v/9")))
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
    fun `an own provider hidden by percent-encoding, a userId or a stray separator is still refused`() {
        listOf(
            "content://com%2Epickel%2Epickarecipe.files/camera/x.jpg",
            "content://com.pickel.pickarecipe%2efiles/camera/x.jpg",
            "content://10@$OWN.files/x",
            "content://%31%30%40$OWN.files/x",
            "content://$OWN\\files/x",
            "content://$OWN?x/y",
            "content://$OWN#x",
            "content://%63om.pickel.pickarecipe.files/x",
        ).forEach { uri ->
            types[uri] = "image/jpeg"
            assertEquals(uri, Shared.Unsupported, parse(streams = listOf(uri)))
        }
        assertEquals(OWN + ".files", shareAuthority("content://com%2Epickel%2Epickarecipe.files/camera/x.jpg"))
        assertEquals("media", shareAuthority("content://media/external/images/1"))
        assertEquals("a%zb", shareAuthority("content://a%zb/x"))
    }

    @Test
    fun `a URI the resolver finds in this app is refused, whatever its text says`() {
        val all = images(1, 2)
        own = { it == all[1] }
        assertEquals(Shared.Unsupported, parse(Intent.ACTION_SEND_MULTIPLE, streams = all))
    }

    @Test
    fun `only the photos that would be imported are typed, and typing stops at the first other type`() {
        val all = images(*IntArray(300) { it + 1 })
        types[all[100]] = "application/pdf"
        assertEquals(Shared.Photos(all.take(MAX_PHOTOS), 300), parse(Intent.ACTION_SEND_MULTIPLE, streams = all))
        assertEquals(MAX_PHOTOS, typed.size)
        typed.clear()
        types[all[1]] = "video/mp4"
        assertEquals(Shared.Unsupported, parse(Intent.ACTION_SEND_MULTIPLE, streams = all))
        assertEquals(2, typed.size)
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
