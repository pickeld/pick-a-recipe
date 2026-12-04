package com.pickel.pickarecipe.share

import androidx.lifecycle.SavedStateHandle
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.TokenPair
import java.io.ByteArrayInputStream
import java.io.FileNotFoundException
import java.io.InputStream
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

private val JPEG = byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 0xE0.toByte()) + ByteArray(60)
private val PNG = byteArrayOf(0x89.toByte(), 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A) + ByteArray(8)
private val WEBP = "RIFF\u0000\u0000\u0000\u0000WEBPVP8 ".toByteArray(Charsets.US_ASCII)
private val PDF = "%PDF-1.7\n...".toByteArray(Charsets.US_ASCII)
private const val STAGED = """{"token":"tok_123-x","kind":"photo","count":1,"recipes":[]}"""

/** Shared files in memory; a [Long] entry is a stream of that many bytes after a JPEG header, never held whole. */
private class FakeFiles : SharedFiles {
    val bytes = mutableMapOf<String, ByteArray>()
    val endless = mutableMapOf<String, Long>()
    val sizes = mutableMapOf<String, Long>()
    val unreadable = mutableSetOf<String>()
    var maxRead = 0

    override fun size(uri: String) = sizes[uri]

    override fun open(uri: String): InputStream {
        if (uri in unreadable) throw SecurityException("grant ended")
        bytes[uri]?.let { return ByteArrayInputStream(it) }
        val length = endless[uri] ?: throw FileNotFoundException(uri)
        return object : InputStream() {
            var position = 0L
            override fun read(): Int = if (position >= length) -1 else JPEG.getOrElse((position++).toInt()) { 0 }.toInt() and 0xFF
            override fun read(b: ByteArray, off: Int, len: Int): Int {
                if (position >= length) return -1
                val n = minOf(len.toLong(), length - position).toInt()
                for (i in 0 until n) b[off + i] = JPEG.getOrElse((position + i).toInt()) { 0 }
                position += n
                maxRead = maxOf(maxRead, n)
                return n
            }
        }
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class FileImporterTest {
    private val server = MockWebServer()
    private val client = OkHttpClient.Builder().readTimeout(5, TimeUnit.SECONDS).retryOnConnectionFailure(false).build()
    private val files = FakeFiles()
    private val importer = FileImporter(client, files)
    private val base get() = server.url("/recipes").toString()

    @Before
    fun setUp() = server.start()

    @After
    fun tearDown() = server.close()

    private fun reply(code: Int, body: String = "") = server.enqueue(MockResponse.Builder().code(code).body(body).build())

    private fun upload(shared: Shared) = runBlocking { importer.upload(base, shared) }

    @Test
    fun `photos go to the photos endpoint as one multipart field each`() {
        files.bytes["c://1"] = JPEG
        files.bytes["c://2"] = PNG
        files.bytes["c://3"] = WEBP
        reply(200, STAGED)
        assertEquals(ShareOutcome.Staged("tok_123-x"), upload(Shared.Photos(listOf("c://1", "c://2", "c://3"))))
        val request = server.takeRequest()
        assertEquals("/recipes/api/kitchen/import/photos", request.url.encodedPath)
        assertTrue(request.headers["Content-Type"]!!.startsWith("multipart/form-data"))
        val body = request.body!!.utf8()
        assertEquals(3, Regex("name=\"photos\"").findAll(body).count())
    }

    @Test
    fun `a PDF goes to the file endpoint with a pdf name`() {
        files.bytes["c://r"] = PDF
        reply(200, """{"token":"t1","kind":"pdf"}""")
        assertEquals(ShareOutcome.Staged("t1"), upload(Shared.Pdf("c://r")))
        val request = server.takeRequest()
        assertEquals("/recipes/api/kitchen/import/file", request.url.encodedPath)
        val body = request.body!!.utf8()
        assertTrue(body.contains("name=\"file\"; filename=\"shared.pdf\""))
        assertTrue(body.contains("%PDF-1.7"))
    }

    @Test
    fun `bytes that are not what the type claimed are never sent`() {
        files.bytes["c://fake"] = "<html>not a photo".toByteArray()
        files.bytes["c://pdf-as-photo"] = PDF
        files.bytes["c://jpeg-as-pdf"] = JPEG
        assertEquals(ShareOutcome.Failed(FileProblem.Unsupported), upload(Shared.Photos(listOf("c://fake"))))
        assertEquals(ShareOutcome.Failed(FileProblem.Unsupported), upload(Shared.Photos(listOf("c://pdf-as-photo"))))
        assertEquals(ShareOutcome.Failed(FileProblem.Unsupported), upload(Shared.Pdf("c://jpeg-as-pdf")))
        assertEquals(0, server.requestCount)
    }

    @Test
    fun `a provider size over the cap is refused before sending`() {
        files.bytes["c://1"] = JPEG
        files.sizes["c://1"] = MAX_PHOTO_BYTES + 1
        assertEquals(ShareOutcome.Failed(FileProblem.TooLarge), upload(Shared.Photos(listOf("c://1"))))
        assertEquals(0, server.requestCount)
    }

    @Test
    fun `a stream past the cap is cut off while streaming, whatever size it claimed`() {
        files.endless["c://big"] = MAX_PHOTO_BYTES + 1_000_000
        reply(200, STAGED)
        assertEquals(ShareOutcome.Failed(FileProblem.TooLarge), upload(Shared.Photos(listOf("c://big"))))
        // Read in chunks, never as a whole.
        assertTrue(files.maxRead <= 64 * 1024)
        files.sizes["c://big"] = 10
        assertEquals(ShareOutcome.Failed(FileProblem.Unreadable), upload(Shared.Photos(listOf("c://big"))))
    }

    @Test
    fun `a stream shorter than the provider's size is unreadable, not unreachable`() {
        files.bytes["c://short"] = JPEG
        files.sizes["c://short"] = JPEG.size + 100L
        assertEquals(ShareOutcome.Failed(FileProblem.Unreadable), upload(Shared.Photos(listOf("c://short"))))
    }

    @Test
    fun `closing the sheet cancels an upload the server has not answered`() {
        files.bytes["c://1"] = JPEG
        server.enqueue(MockResponse.Builder().code(200).body(STAGED).headersDelay(60, TimeUnit.SECONDS).build())
        val scope = CoroutineScope(Dispatchers.Default)
        val job = scope.launch { importer.upload(base, Shared.Photos(listOf("c://1"))) }
        server.takeRequest()
        val started = System.nanoTime()
        job.cancel()
        runBlocking { withTimeout(5_000) { job.join() } }
        assertTrue(System.nanoTime() - started < TimeUnit.SECONDS.toNanos(5))
    }

    @Test
    fun `a file exactly at the cap is sent`() {
        files.endless["c://edge"] = MAX_PHOTO_BYTES
        reply(200, STAGED)
        assertEquals(ShareOutcome.Staged("tok_123-x"), upload(Shared.Photos(listOf("c://edge"))))
    }

    @Test
    fun `a file whose grant ended is unreadable, and nothing is sent`() {
        files.bytes["c://1"] = JPEG
        files.unreadable += "c://1"
        assertEquals(ShareOutcome.Failed(FileProblem.Unreadable), upload(Shared.Photos(listOf("c://1"))))
        assertEquals(ShareOutcome.Failed(FileProblem.Unreadable), upload(Shared.Pdf("c://gone")))
        assertEquals(0, server.requestCount)
    }

    @Test
    fun `statuses map to outcomes, not to the server's English text`() {
        assertEquals(ShareOutcome.Staged("abc"), fileOutcomeOf(200, null, """{"token":"abc"}"""))
        assertEquals(ShareOutcome.Failed(FileProblem.Refused), fileOutcomeOf(200, null, """{"token":"../x"}"""))
        assertEquals(ShareOutcome.Failed(FileProblem.Refused), fileOutcomeOf(200, null, "not json"))
        assertEquals(ShareOutcome.SignedOut, fileOutcomeOf(401, null, ""))
        assertEquals(ShareOutcome.Failed(FileProblem.TooLarge), fileOutcomeOf(413, null, """{"error":"Upload is too large"}"""))
        assertEquals(ShareOutcome.Failed(FileProblem.NothingFound), fileOutcomeOf(422, null, """{"error":"No recipes"}"""))
        assertEquals(ShareOutcome.Failed(FileProblem.Unsupported), fileOutcomeOf(400, null, """{"error":"Unsupported file"}"""))
        assertEquals(ShareOutcome.Failed(FileProblem.Refused), fileOutcomeOf(403, null, ""))
        assertEquals(ShareOutcome.Busy(30_000), fileOutcomeOf(429, "30", ""))
        assertEquals(ShareOutcome.Unreachable, fileOutcomeOf(503, null, ""))
        assertEquals(ShareOutcome.Unreachable, fileOutcomeOf(502, null, ""))
        assertEquals(ShareOutcome.Unreachable, fileOutcomeOf(408, null, ""))
    }

    @Test
    fun `a shared file is never asked to be shared as a link again`() {
        val files = listOf(Shared.Photos(listOf("c://1")), Shared.Pdf("c://p"), Shared.Video("c://v"))
        files.forEach {
            assertEquals(R.string.share_signed_out_file_body, signedOutBody(it))
            assertEquals(R.string.share_refused_file_title to R.string.share_refused_file_body, refusedText(it))
        }
        val link = Shared.Link("https://example.com/r")
        assertEquals(R.string.share_signed_out_body, signedOutBody(link))
        assertEquals(R.string.share_refused_title to R.string.share_refused_body, refusedText(link))
    }

    @Test
    fun `every problem has its own localized title and body`() {
        val texts = FileProblem.entries.map(::problemText)
        assertEquals(FileProblem.entries.size, texts.toSet().size)
        assertEquals(R.string.share_too_large_title to R.string.share_too_large_body, problemText(FileProblem.TooLarge))
        assertEquals(R.string.share_nothing_found_title to R.string.share_nothing_found_body, problemText(FileProblem.NothingFound))
        assertEquals(R.string.share_unreadable_title to R.string.share_unreadable_body, problemText(FileProblem.Unreadable))
    }

    @Test
    fun `server errors come back as outcomes`() {
        files.bytes["c://r"] = PDF
        reply(422, """{"error":"This PDF has no text layer"}""")
        assertEquals(ShareOutcome.Failed(FileProblem.NothingFound), upload(Shared.Pdf("c://r")))
        reply(401)
        assertEquals(ShareOutcome.SignedOut, upload(Shared.Pdf("c://r")))
        val gone = base
        server.close()
        assertEquals(ShareOutcome.Unreachable, runBlocking { importer.upload(gone, Shared.Pdf("c://r")) })
    }

    @Test
    fun `the share flow uploads after the tap and opens the staged batch`() {
        files.bytes["c://1"] = JPEG
        reply(200, STAGED)
        val session = Session(base, TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))
        val saved = SavedStateHandle()
        val shared = Shared.Photos(listOf("c://1"))
        val vm = ShareViewModel(shared, saved, { session }, { s, item, _, _ -> importer.upload(s, item) })
        assertEquals(ShareState.Confirm(shared), vm.state.value)
        assertEquals(0, server.requestCount)
        Dispatchers.setMain(UnconfinedTestDispatcher())
        try {
            vm.confirm()
            val done = runBlocking { withTimeout(10_000) { vm.state.first { it !is ShareState.Working } } }
            assertEquals(ShareState.Staged(base, "tok_123-x"), done)
        } finally {
            Dispatchers.resetMain()
        }
        // A restored sheet opens the same batch and sends nothing more.
        val restored = ShareViewModel(shared, saved, { session }, { _, _, _, _ -> error("posted twice") })
        assertEquals(ShareState.Staged(base, "tok_123-x"), restored.state.value)
        assertEquals(1, server.requestCount)
    }
}
