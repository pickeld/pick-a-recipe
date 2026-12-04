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
import kotlinx.coroutines.async
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.withTimeout
import java.util.concurrent.ConcurrentLinkedQueue
import java.util.concurrent.CopyOnWriteArrayList
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

private fun ascii(text: String) = text.toByteArray(Charsets.ISO_8859_1)
private val MP4 = ascii("\u0000\u0000\u0000\u0018ftypisom\u0000\u0000\u0002\u0000") + ByteArray(40)
private val MOV = ascii("\u0000\u0000\u0000\u0014ftypqt  ") + ByteArray(8)
private val GP3 = ascii("\u0000\u0000\u0000\u0014ftyp3gp4") + ByteArray(8)
private val MKV = byteArrayOf(0x1A, 0x45, 0xDF.toByte(), 0xA3.toByte()) + ByteArray(20)
private val HEIC = ascii("\u0000\u0000\u0000\u0018ftypheic") + ByteArray(8)
private const val ME = "/recipes/api/mobile/me"
private const val QUEUED = """{"job_id":"job-7","status":"queued","url":"upload:00000000000000000000000000000000","queue_position":1,"message":"Job queued for processing"}"""

/** Shared videos in memory; an [endless] entry is that many bytes after an MP4 header, never held whole. */
private class FakeVideos : SharedFiles {
    val bytes = mutableMapOf<String, ByteArray>()
    val endless = mutableMapOf<String, Long>()
    val sizes = mutableMapOf<String, Long>()
    val names = mutableMapOf<String, String>()
    var opens = 0

    override fun size(uri: String) = sizes[uri]

    override fun name(uri: String) = names[uri]

    override fun open(uri: String): InputStream {
        opens++
        bytes[uri]?.let { return ByteArrayInputStream(it) }
        val length = endless[uri] ?: throw FileNotFoundException(uri)
        return object : InputStream() {
            var position = 0L
            override fun read(): Int = if (position >= length) -1 else MP4.getOrElse((position++).toInt()) { 0 }.toInt() and 0xFF
            override fun read(b: ByteArray, off: Int, len: Int): Int {
                if (position >= length) return -1
                val n = minOf(len.toLong(), length - position).toInt()
                for (i in 0 until n) b[off + i] = MP4.getOrElse((position + i).toInt()) { 0 }
                position += n
                return n
            }
        }
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class VideoImporterTest {
    private val server = MockWebServer()
    private val client = OkHttpClient.Builder().retryOnConnectionFailure(false).build()
    private val files = FakeVideos()
    private val importer = VideoImporter(client, files)
    private val base get() = server.url("/recipes").toString()

    /** The checks before each upload (any GET) answer [me]; every POST takes the next of [replies]. */
    private val replies = ConcurrentLinkedQueue<MockResponse>()
    private val paths = CopyOnWriteArrayList<String>()
    private var me = MockResponse(200, body = "{}")
    private val meNext = ConcurrentLinkedQueue<MockResponse>()
    private val uploads get() = paths.count { it.startsWith("POST") }

    @Before
    fun setUp() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                paths += "${request.method} ${request.url.encodedPath}"
                return if (request.method == "GET") meNext.poll() ?: me else replies.poll() ?: MockResponse(599)
            }
        }
        server.start()
    }

    @After
    fun tearDown() = server.close()

    private fun reply(code: Int, body: String = "", retryAfter: String? = null) = replies.add(
        MockResponse.Builder().code(code).body(body).apply { retryAfter?.let { addHeader("Retry-After", it) } }.build(),
    )

    /** The next request that is not the check before an upload. */
    private fun takeUpload(): RecordedRequest {
        while (true) server.takeRequest().takeIf { it.method != "GET" }?.let { return it }
    }

    private fun upload(video: Shared.Video, key: String = "key-12345") = runBlocking { importer.upload(base, video, key) }

    @Test
    fun `the provider's display name goes as the file name, cleaned, and a name that says nothing is left empty`() {
        files.bytes["c://v"] = MP4
        files.sizes["c://v"] = MP4.size.toLong()
        files.names["c://v"] = "Shakshuka\u202E night.mp4"
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://v")))
        val body = takeUpload().body!!.string(Charsets.UTF_8)
        assertTrue(body.contains("name=\"video\"; filename=\"Shakshuka night.mp4\""))
    }

    @Test
    fun `release closes the idle connection, so the next upload opens its own`() {
        files.bytes["c://v"] = MP4
        files.sizes["c://v"] = MP4.size.toLong()
        reply(200, QUEUED)
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://v")))
        val first = takeUpload().connectionIndex
        importer.release()
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://v"), "key-67890"))
        assertTrue(takeUpload().connectionIndex > first)
    }

    @Test
    fun `a file name is the last segment without control or format characters, and a meaningless one is dropped`() {
        assertEquals("VID_20261203_101112.mp4", uploadFileName("VID_20261203_101112.mp4"))
        assertEquals("a b.mov", uploadFileName("/sdcard/DCIM/a \t\n b.mov"))
        assertEquals("שקשוקה.mp4", uploadFileName("C:\\x\\שקשוקה.mp4"))
        assertEquals("x".repeat(MAX_FILE_NAME_CHARS), uploadFileName("x".repeat(300)))
        // The cap counts code points, as the server does: an emoji at the edge stays whole.
        val emoji = "\uD83C\uDF73"
        val edge = "x".repeat(MAX_FILE_NAME_CHARS - 1) + emoji
        assertEquals(edge, uploadFileName(edge + "yy.mp4"))
        assertEquals(emoji.repeat(MAX_FILE_NAME_CHARS), uploadFileName(emoji.repeat(250) + ".mp4"))
        listOf(null, "", "   ", "video", "Video.mp4", "video.MOV", "1000012345.mp4", "42", ".mp4", "\u200F\u200B").forEach {
            assertNull(it, uploadFileName(it))
        }
    }

    @Test
    fun `the containers the server sniffs pass, still images and other bytes do not`() {
        listOf(MP4, MOV, GP3, MKV).forEach { assertTrue(isSupportedVideo(it)) }
        assertFalse(isSupportedVideo(HEIC))
        assertFalse(isSupportedVideo(ascii("\u0000\u0000\u0000\u0018ftypavif") + ByteArray(8)))
        assertFalse(isSupportedVideo(byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 0xE0.toByte()) + ByteArray(12)))
        assertFalse(isSupportedVideo(ascii("%PDF-1.7\n....")))
        assertFalse(isSupportedVideo(ascii("\u0000\u0000\u0000\u0018ftyp")))
        assertFalse(isSupportedVideo(ByteArray(0)))
    }

    @Test
    fun `a video goes to the upload endpoint with a fixed length, its key, caption and title`() {
        files.bytes["c://v"] = MP4
        files.sizes["c://v"] = MP4.size.toLong()
        reply(200, QUEUED)
        val video = Shared.Video("c://v", text = "Recipe: https://example.com/r", title = "Shakshuka")
        assertEquals(ShareOutcome.Started("job-7"), upload(video, "key-abcdefgh"))
        val request = takeUpload()
        assertEquals("/recipes/api/jobs/upload", request.url.encodedPath)
        assertEquals("key-abcdefgh", request.headers["Idempotency-Key"])
        assertTrue(request.headers["Content-Type"]!!.startsWith("multipart/form-data"))
        assertEquals(request.bodySize, request.headers["Content-Length"]!!.toLong())
        assertNull(request.headers["Transfer-Encoding"])
        val body = request.body!!.string(Charsets.ISO_8859_1)
        // No display name: an empty one, so the server titles the job "Uploaded video", not "video".
        assertTrue(body.contains("name=\"video\"; filename=\"\"\r\nContent-Type: application/octet-stream"))
        assertTrue(Regex("name=\"text\"\r\n(?:[^\r\n]+\r\n)*\r\nRecipe: https://example.com/r\r\n").containsMatchIn(body))
        assertTrue(Regex("name=\"title\"\r\n(?:[^\r\n]+\r\n)*\r\nShakshuka\r\n").containsMatchIn(body))
        assertTrue(body.contains("ftypisom"))
        assertEquals(1f, importer.progress.value)
    }

    @Test
    fun `a provider size over the server's cap is refused before any byte is sent`() {
        files.endless["c://big"] = 100
        files.sizes["c://big"] = MAX_VIDEO_BYTES + 1
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLarge, MAX_VIDEO_BYTES), upload(Shared.Video("c://big")))
        assertEquals(1, files.opens) // the head only
        assertEquals(0, uploads)
    }

    @Test
    fun `bytes that are not a video are never sent`() {
        files.bytes["c://heic"] = HEIC
        files.bytes["c://html"] = ascii("<html>not a video</html>")
        assertEquals(ShareOutcome.Failed(FileProblem.VideoUnsupported), upload(Shared.Video("c://heic")))
        assertEquals(ShareOutcome.Failed(FileProblem.VideoUnsupported), upload(Shared.Video("c://html")))
        assertEquals(0, server.requestCount)
    }

    @Test
    fun `an unknown size is counted first, so the upload still has a Content-Length`() {
        files.endless["c://nosize"] = 200_000
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://nosize")))
        val request = takeUpload()
        assertTrue(request.headers["Content-Length"]!!.toLong() > 200_000)
        assertEquals(request.bodySize, request.headers["Content-Length"]!!.toLong())
    }

    @Test
    fun `the check runs again after a fresh count, so a token that expired while counting is refreshed`() {
        files.endless["c://nosize"] = 200_000
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://nosize")))
        assertEquals(listOf("GET /recipes/api/jobs/upload", "GET /recipes/api/jobs/upload", "POST /recipes/api/jobs/upload"), paths)
        // A cached count needs no second check.
        paths.clear()
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://nosize")))
        assertEquals(listOf("GET /recipes/api/jobs/upload", "POST /recipes/api/jobs/upload"), paths)
        // The sign-in ended while counting: nothing is sent.
        files.endless["c://other"] = 200_000
        meNext.add(MockResponse(200, body = "{}"))
        me = MockResponse(401)
        assertEquals(ShareOutcome.SignedOut, upload(Shared.Video("c://other")))
        assertEquals(1, uploads) // since the clear: the cached one
    }

    @Test
    fun `an unknown size past the cap is refused after counting, without sending`() {
        files.endless["c://huge"] = MAX_VIDEO_BYTES + 1
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLarge, MAX_VIDEO_BYTES), upload(Shared.Video("c://huge")))
        assertEquals(0, uploads)
    }

    @Test
    fun `a video that changed size under the share is unreadable`() {
        files.bytes["c://short"] = MP4
        files.sizes["c://short"] = MP4.size + 100L
        assertEquals(ShareOutcome.Failed(FileProblem.Unreadable), upload(Shared.Video("c://short")))
        assertEquals(ShareOutcome.Failed(FileProblem.Unreadable), upload(Shared.Video("c://gone")))
    }

    @Test
    fun `long captions and titles are cut to the server's byte limits on a character boundary`() {
        assertEquals("abc", utf8Prefix("abc", 3))
        assertEquals("ab", utf8Prefix("abc", 2))
        assertEquals("ש", utf8Prefix("של", 3))
        assertEquals("a", utf8Prefix("a\uD83C\uDF73", 4))
        assertNull(utf8Prefix("", 10))
        assertNull(utf8Prefix(null, 10))
        files.bytes["c://v"] = MP4
        reply(200, QUEUED)
        upload(Shared.Video("c://v", text = "ק".repeat(MAX_VIDEO_TEXT_BYTES), title = "x".repeat(2000)))
        val body = takeUpload().body!!.utf8()
        assertTrue(body.contains("ק".repeat(MAX_VIDEO_TEXT_BYTES / 2) + "\r\n"))
        assertTrue(body.contains("x".repeat(MAX_VIDEO_TITLE_BYTES) + "\r\n"))
        assertFalse(body.contains("x".repeat(MAX_VIDEO_TITLE_BYTES + 1)))
    }

    @Test
    fun `codes map to their own outcomes, then statuses`() {
        fun err(code: String) = """{"error":"English text","code":"$code"}"""
        assertEquals(ShareOutcome.Failed(FileProblem.Refused), videoOutcomeOf(200, null, "{}"))
        assertEquals(ShareOutcome.SignedOut, videoOutcomeOf(401, null, """{"error":"Authentication required"}"""))
        assertEquals(ShareOutcome.Failed(FileProblem.Refused), videoOutcomeOf(400, null, err("bad_request")))
        assertEquals(ShareOutcome.Failed(FileProblem.Refused), videoOutcomeOf(403, null, err("forbidden")))
        assertEquals(ShareOutcome.Failed(FileProblem.VideoUploadTooSlow), videoOutcomeOf(408, null, err("timeout")))
        assertEquals(ShareOutcome.Failed(FileProblem.VideoUploadTooSlow), videoOutcomeOf(408, null, "<html>Request Timeout</html>"))
        // 409: this share's own earlier upload still holds the key.
        assertEquals(ShareOutcome.Busy(5_000, earlierTry = true), videoOutcomeOf(409, "5", err("busy")))
        assertEquals(ShareOutcome.Busy(DEFAULT_BUSY_MILLIS, earlierTry = true), videoOutcomeOf(409, null, err("busy")))
        assertEquals(ShareOutcome.Busy(DEFAULT_BUSY_MILLIS, earlierTry = true), videoOutcomeOf(409, null, ""))
        // The server gave up on a stalled body and freed the key: retryable, never "too slow".
        assertEquals(ShareOutcome.Unreachable, videoOutcomeOf(503, null, err("stalled")))
        assertEquals(ShareOutcome.Unreachable, videoOutcomeOf(503, "30", err("stalled")))
        // No max_bytes: a form field was too large, not the video.
        assertEquals(ShareOutcome.Failed(FileProblem.Refused), videoOutcomeOf(413, null, err("too_large")))
        assertEquals(
            ShareOutcome.Failed(FileProblem.VideoTooLarge, 52_428_800),
            videoOutcomeOf(413, null, """{"error":"Too large","code":"too_large","max_bytes":52428800}"""),
        )
        assertEquals(ShareOutcome.Failed(FileProblem.VideoUnsupported), videoOutcomeOf(415, null, err("unsupported_type")))
        assertEquals(ShareOutcome.Failed(FileProblem.VideoUnreadable), videoOutcomeOf(422, null, err("unreadable")))
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLong), videoOutcomeOf(422, null, err("too_long")))
        assertEquals(ShareOutcome.Busy(20_000), videoOutcomeOf(429, "20", err("rate_limited")))
        assertEquals(ShareOutcome.Failed(FileProblem.TooManyUploads), videoOutcomeOf(429, "60", err("too_many_uploads")))
        assertEquals(ShareOutcome.Busy(30_000), videoOutcomeOf(503, "30", err("busy")))
        assertEquals(ShareOutcome.Failed(FileProblem.ServerFull), videoOutcomeOf(503, "60", err("storage_full")))
        // No code: a proxy's page, or an unknown code.
        assertEquals(ShareOutcome.Failed(FileProblem.ProxyTooLarge), videoOutcomeOf(413, null, "<html>Request Entity Too Large</html>"))
        assertEquals(ShareOutcome.Failed(FileProblem.ProxyTooLarge), videoOutcomeOf(413, null, ""))
        assertEquals(ShareOutcome.Failed(FileProblem.VideoUnsupported), videoOutcomeOf(415, null, err("new_code")))
        assertEquals(ShareOutcome.Unreachable, videoOutcomeOf(502, null, "Bad gateway"))
        assertEquals(ShareOutcome.Unreachable, videoOutcomeOf(429, null, ""))
        assertEquals(ShareOutcome.Failed(FileProblem.Refused), videoOutcomeOf(404, null, ""))
    }

    @Test
    fun `every video problem has its own localized text`() {
        val texts = FileProblem.entries.map(::problemText)
        assertEquals(FileProblem.entries.size, texts.toSet().size)
        assertEquals(R.string.share_too_many_uploads_title to R.string.share_too_many_uploads_body, problemText(FileProblem.TooManyUploads))
        assertEquals(R.string.share_too_large_title to R.string.share_video_too_large_body, problemText(FileProblem.VideoTooLarge))
        assertEquals(R.string.share_video_too_slow_title to R.string.share_video_too_slow_body, problemText(FileProblem.VideoUploadTooSlow))
        assertEquals(R.string.share_too_large_title to R.string.share_proxy_too_large_body, problemText(FileProblem.ProxyTooLarge))
    }

    @Test
    fun `a provider size of 0 is unknown, so the stream is counted`() {
        files.endless["c://zero"] = 200_000
        files.sizes["c://zero"] = 0
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://zero")))
        assertTrue(takeUpload().headers["Content-Length"]!!.toLong() > 200_000)
    }

    @Test
    fun `a retry after busy reuses the counted length instead of reading the file again`() {
        files.endless["c://nosize"] = 200_000
        reply(409, """{"error":"busy","code":"busy"}""", retryAfter = "1")
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Busy(1_000, earlierTry = true), upload(Shared.Video("c://nosize")))
        val first = files.opens
        assertEquals(3, first) // head, count, body
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://nosize")))
        assertEquals(first + 2, files.opens) // head, body
    }

    @Test
    fun `a file growing past its declared length is unreadable even at the cap`() {
        files.endless["c://grows"] = 40
        fun write(length: Long?) = try {
            CappedStreamBody(files, "c://grows", 20, "application/octet-stream".toMediaType(), length, tooLarge = FileProblem.VideoTooLarge)
                .writeTo(Buffer())
            null
        } catch (e: FileProblemException) {
            e.problem
        }
        assertEquals(FileProblem.Unreadable, write(20))
        assertEquals(FileProblem.VideoTooLarge, write(null))
    }

    @Test
    fun `closing the sheet cancels an upload the server has not answered`() {
        files.bytes["c://v"] = MP4
        replies.add(MockResponse.Builder().code(200).body(QUEUED).headersDelay(60, TimeUnit.SECONDS).build())
        val job = CoroutineScope(Dispatchers.Default).launch { importer.upload(base, Shared.Video("c://v"), "key-12345") }
        takeUpload()
        val started = System.nanoTime()
        job.cancel()
        runBlocking { withTimeout(5_000) { job.join() } }
        assertTrue(System.nanoTime() - started < TimeUnit.SECONDS.toNanos(5))
    }

    @Test
    fun `a lost network ends an upload the server has not answered as unreachable, at once`() {
        files.bytes["c://v"] = MP4
        replies.add(MockResponse.Builder().code(200).body(QUEUED).headersDelay(60, TimeUnit.SECONDS).build())
        val result = CoroutineScope(Dispatchers.Default).async { importer.upload(base, Shared.Video("c://v"), "key-12345") }
        takeUpload()
        val started = System.nanoTime()
        importer.dropConnection()
        assertEquals(ShareOutcome.Unreachable, runBlocking { withTimeout(5_000) { result.await() } })
        assertTrue(System.nanoTime() - started < TimeUnit.SECONDS.toNanos(5))
    }

    @Test
    fun `a lost network ends the check before the upload, and the next upload starts afresh`() {
        files.bytes["c://v"] = MP4
        meNext.add(MockResponse.Builder().code(200).body("{}").headersDelay(60, TimeUnit.SECONDS).build())
        val result = CoroutineScope(Dispatchers.Default).async { importer.upload(base, Shared.Video("c://v"), "key-12345") }
        server.takeRequest()
        importer.dropConnection()
        assertEquals(ShareOutcome.Unreachable, runBlocking { withTimeout(5_000) { result.await() } })
        assertEquals(0, uploads)
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://v")))
    }

    @Test
    fun `a stalled write fails within a minute, and the answer may take the server's check and a proxy's forwarding`() {
        assertTrue(VideoImporter.WRITE_TIMEOUT_SECONDS in 30..60)
        // ffprobe's 30 s cap (video_upload._PROBE_TIMEOUT) and about a minute for a buffering proxy.
        assertTrue(VideoImporter.READ_TIMEOUT_SECONDS >= 30 + 60)
    }

    @Test
    fun `closing the sheet stops counting a file of unknown size`() {
        files.endless["c://slow"] = Long.MAX_VALUE
        val job = CoroutineScope(Dispatchers.Default).launch { importer.upload(base, Shared.Video("c://slow"), "key-12345") }
        runBlocking { withTimeout(5_000) { while (files.opens < 2) Thread.sleep(5) } }
        job.cancel()
        runBlocking { withTimeout(5_000) { job.join() } }
        assertEquals(0, uploads)
    }

    @Test
    fun `the share flow uploads after the tap, reuses its key on retry, and a restored sheet asks again`() {
        files.bytes["c://v"] = MP4
        val session = Session(base, TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))
        val saved = SavedStateHandle()
        val video = Shared.Video("c://v", text = "caption")
        var minted = 0
        fun model(current: Session = session) = ShareViewModel(
            video,
            saved,
            { current },
            { s, item, key, _ -> importer.upload(s, item as Shared.Video, key) },
            newKey = { "key-share-${++minted}" },
        )
        Dispatchers.setMain(UnconfinedTestDispatcher())
        try {
            fun ShareViewModel.settle() = runBlocking { withTimeout(10_000) { state.first { it !is ShareState.Working } } }
            val first = model()
            assertEquals(ShareState.Confirm(video), first.state.value)
            assertEquals(0, server.requestCount)
            reply(502)
            first.confirm()
            assertEquals(ShareState.Unreachable(video), first.settle())
            reply(200, QUEUED)
            first.retry()
            assertEquals(ShareState.Started(video, base, "job-7"), first.settle())
            assertEquals("key-share-1", takeUpload().headers["Idempotency-Key"])
            assertEquals("key-share-1", takeUpload().headers["Idempotency-Key"])

            // Process death mid-upload: nothing restarts by itself, and the tap reuses the key.
            val lost = SavedStateHandle(mapOf(ShareViewModel.KEY_IDEMPOTENCY to "key-share-1", ShareViewModel.KEY_ACCOUNT to shareAccount(session)))
            val restored = ShareViewModel(video, lost, { session }, { s, item, key, _ -> importer.upload(s, item as Shared.Video, key) })
            assertEquals(ShareState.Confirm(video), restored.state.value)
            assertEquals(2, uploads)
            reply(200, QUEUED)
            restored.confirm()
            assertEquals(ShareState.Started(video, base, "job-7"), restored.settle())
            assertEquals("key-share-1", takeUpload().headers["Idempotency-Key"])

            // Another account in use: back to Confirm, nothing uploaded.
            val other = Session(base, TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-other"))
            val bound = SavedStateHandle(mapOf(ShareViewModel.KEY_IDEMPOTENCY to "key-share-1", ShareViewModel.KEY_ACCOUNT to shareAccount(session)))
            val switched = ShareViewModel(video, bound, { other }, { s, item, key, _ -> importer.upload(s, item as Shared.Video, key) })
            switched.confirm()
            assertEquals(ShareState.Confirm(video, switchedTo = base), switched.state.value)
            assertEquals(3, uploads)
        } finally {
            Dispatchers.resetMain()
        }
    }

    @Test
    fun `the sheet leaves a video's size to the server's cap, and shows the cap it refused`() {
        val big = Shared.Video("c://v", size = MAX_VIDEO_BYTES + 1)
        val vm = ShareViewModel(big, SavedStateHandle(), { null }, { _, _, _, _ -> error("posted") })
        assertEquals(ShareState.Confirm(big), vm.state.value)
        val session = Session("https://r", TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))
        Dispatchers.setMain(UnconfinedTestDispatcher())
        try {
            val refused = ShareViewModel(big, SavedStateHandle(), { session }, { _, _, _, _ -> ShareOutcome.Failed(FileProblem.VideoTooLarge, 1_000) })
            refused.confirm()
            assertEquals(ShareState.Failed(FileProblem.VideoTooLarge, 1_000), refused.state.value)
        } finally {
            Dispatchers.resetMain()
        }
    }

    @Test
    fun `a cheap authenticated check goes before the upload, on the same client`() {
        files.bytes["c://v"] = MP4
        files.sizes["c://v"] = MP4.size.toLong()
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://v")))
        assertEquals(listOf("GET /recipes/api/jobs/upload", "POST /recipes/api/jobs/upload"), paths)
    }

    @Test
    fun `the limits are read from the check, and a believable max_bytes only`() {
        assertEquals(UploadLimits(52_428_800, 600), uploadLimitsOf("""{"max_bytes":52428800,"max_seconds":600}"""))
        assertEquals(UploadLimits(52_428_800), uploadLimitsOf("""{"max_bytes":52428800,"max_seconds":"600"}"""))
        assertNull(uploadLimitsOf("""{"max_seconds":600}"""))
        assertNull(uploadLimitsOf("""{"max_bytes":"52428800"}"""))
        assertNull(uploadLimitsOf("""{"max_bytes":0}"""))
        assertNull(uploadLimitsOf("""{"max_bytes":${MAX_SERVER_VIDEO_BYTES + 1}}"""))
        assertNull(uploadLimitsOf("<html>"))
    }

    @Test
    fun `a file past the server's own cap is refused locally, naming that cap`() {
        files.bytes["c://v"] = MP4 + ByteArray(100)
        files.sizes["c://v"] = MP4.size + 100L
        me = MockResponse(200, body = """{"max_bytes":100,"max_seconds":60}""")
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLarge, 100), upload(Shared.Video("c://v")))
        files.sizes.remove("c://v")
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLarge, 100), upload(Shared.Video("c://v")))
        assertEquals(0, uploads)
    }

    @Test
    fun `a server set higher than the default takes a larger file`() {
        files.endless["c://v"] = MAX_VIDEO_BYTES + 1
        files.sizes["c://v"] = MAX_VIDEO_BYTES + 1
        me = MockResponse(200, body = """{"max_bytes":${MAX_VIDEO_BYTES * 2},"max_seconds":1200}""")
        replies.add(MockResponse(200, body = QUEUED))
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://v")))
        assertEquals(1, uploads)
    }

    @Test
    fun `the server's caps fill in a refusal that doesn't name them, and a field too large is no size refusal`() {
        files.bytes["c://v"] = MP4
        me = MockResponse(200, body = """{"max_bytes":99614720,"max_seconds":90}""")
        reply(422, """{"error":"Too long","code":"too_long"}""")
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLong, 90), upload(Shared.Video("c://v")))
        reply(413, """{"error":"Too large","code":"too_large","max_bytes":5000}""")
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLarge, 5000), upload(Shared.Video("c://v")))
        reply(413, """{"error":"A form field is too large","code":"too_large"}""")
        assertEquals(ShareOutcome.Failed(FileProblem.Refused), upload(Shared.Video("c://v")))
        reply(413, "<html>Request Entity Too Large</html>")
        assertEquals(ShareOutcome.Failed(FileProblem.ProxyTooLarge), upload(Shared.Video("c://v")))
        // An older server: no length cap known, so the fixed text stays.
        me = MockResponse(200, body = "{}")
        reply(422, """{"error":"Too long","code":"too_long"}""")
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLong), upload(Shared.Video("c://v")))
    }

    @Test
    fun `a server without the limits check gets the old check on mobile me and the default cap`() {
        files.bytes["c://v"] = MP4
        files.sizes["c://v"] = MP4.size.toLong()
        for (old in listOf(404, 405)) {
            paths.clear()
            meNext.add(MockResponse(old))
            reply(200, QUEUED)
            assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://v")))
            assertEquals(listOf("GET /recipes/api/jobs/upload", "GET $ME", "POST /recipes/api/jobs/upload"), paths)
        }
        meNext.add(MockResponse(405))
        meNext.add(MockResponse(401))
        assertEquals(ShareOutcome.SignedOut, upload(Shared.Video("c://v")))
        files.sizes["c://v"] = MAX_VIDEO_BYTES + 1
        meNext.add(MockResponse(404))
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLarge, MAX_VIDEO_BYTES), upload(Shared.Video("c://v")))
        assertEquals(1, uploads) // since the last clear: the 405 one
    }

    @Test
    fun `a retry with the same key gets its job back as Started`() {
        files.bytes["c://v"] = MP4
        reply(502)
        assertEquals(ShareOutcome.Unreachable, upload(Shared.Video("c://v"), "key-replayed"))
        replies.add(MockResponse.Builder().code(200).body(QUEUED).addHeader("Idempotent-Replayed", "true").build())
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://v"), "key-replayed"))
        assertEquals("key-replayed", takeUpload().headers["Idempotency-Key"])
        assertEquals("key-replayed", takeUpload().headers["Idempotency-Key"])
    }

    @Test
    fun `a check the server refuses stops before any byte of the video is sent`() {
        files.bytes["c://v"] = MP4
        me = MockResponse(401)
        assertEquals(ShareOutcome.SignedOut, upload(Shared.Video("c://v")))
        me = MockResponse(503)
        assertEquals(ShareOutcome.Unreachable, upload(Shared.Video("c://v")))
        assertEquals(0, uploads)
    }

    @Test
    fun `a 401 to the upload is never replayed with the body, and Retry is offered while the session lives`() {
        files.bytes["c://v"] = MP4
        var refreshes = 0
        val refreshing = OkHttpClient.Builder().retryOnConnectionFailure(false)
            .authenticator { _, response ->
                refreshes++
                response.request.takeIf { it.header("Authorization") == null }?.newBuilder()?.header("Authorization", "Bearer new")?.build()
            }
            .build()
        val importer = VideoImporter(refreshing, files)
        reply(401)
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Unreachable, runBlocking { importer.upload(base, Shared.Video("c://v"), "key-12345") })
        assertEquals(1, refreshes)
        assertEquals(1, uploads)
        // The sign-in ended: the check after the 401 is refused too.
        meNext.add(MockResponse(200, body = "{}"))
        me = MockResponse(401)
        replies.clear()
        reply(401)
        assertEquals(ShareOutcome.SignedOut, runBlocking { importer.upload(base, Shared.Video("c://v"), "key-12345") })
        assertEquals(2, uploads)
    }

    @Test
    fun `a 401 with a live session after an upload that outlived the token is final, a shorter one is Retry`() {
        files.bytes["c://v"] = MP4
        var clock = 0L
        val refreshing = OkHttpClient.Builder().retryOnConnectionFailure(false)
            .authenticator { _, _ ->
                clock += took
                null
            }
            .build()
        val importer = VideoImporter(refreshing, files) { clock }
        took = VideoImporter.TOKEN_OUTLIVED_MILLIS + 60_000
        reply(401)
        assertEquals(
            ShareOutcome.Failed(FileProblem.VideoUploadOutlivedToken),
            runBlocking { importer.upload(base, Shared.Video("c://v"), "key-12345") },
        )
        took = VideoImporter.TOKEN_OUTLIVED_MILLIS - 60_000
        reply(401)
        assertEquals(ShareOutcome.Unreachable, runBlocking { importer.upload(base, Shared.Video("c://v"), "key-12345") })
        // An ended session stays SignedOut however long the upload took.
        took = VideoImporter.TOKEN_OUTLIVED_MILLIS + 60_000
        meNext.add(MockResponse(200, body = "{}"))
        me = MockResponse(401)
        reply(401)
        assertEquals(ShareOutcome.SignedOut, runBlocking { importer.upload(base, Shared.Video("c://v"), "key-12345") })
        assertEquals(
            R.string.share_video_too_slow_title to R.string.share_video_outlived_token_body,
            problemText(FileProblem.VideoUploadOutlivedToken),
        )
    }

    private var took = 0L

    @Test
    fun `an upload that ends with no sheet in sight posts its outcome with the sheet's own text`() {
        assertEquals(UploadNotice.Started("https://r", "job-7"), noticeOf(ShareOutcome.Started("job-7"), "https://r"))
        assertEquals(
            UploadNotice.Ended(R.string.share_unreachable_title, R.string.share_unreachable_body),
            noticeOf(ShareOutcome.Unreachable, "https://r"),
        )
        assertEquals(UploadNotice.Ended(R.string.share_busy_title, R.string.share_busy_body), noticeOf(ShareOutcome.Busy(0), "https://r"))
        assertEquals(
            UploadNotice.Ended(R.string.share_busy_earlier_title, R.string.share_busy_earlier_body),
            noticeOf(ShareOutcome.Busy(5_000, earlierTry = true), "https://r"),
        )
        assertEquals(
            UploadNotice.Failed(FileProblem.ProxyTooLarge),
            noticeOf(ShareOutcome.Failed(FileProblem.ProxyTooLarge), "https://r"),
        )
        assertEquals(
            UploadNotice.Failed(FileProblem.VideoUploadStopped),
            noticeOf(ShareOutcome.Failed(FileProblem.VideoUploadStopped), "https://r"),
        )
        assertEquals(
            UploadNotice.Failed(FileProblem.VideoTooLarge, 5000),
            noticeOf(ShareOutcome.Failed(FileProblem.VideoTooLarge, 5000), "https://r"),
        )
        assertEquals(
            UploadNotice.Ended(R.string.share_signed_out_title, R.string.share_signed_out_file_body),
            noticeOf(ShareOutcome.SignedOut, "https://r"),
        )
        assertEquals(
            UploadNotice.Ended(R.string.share_refused_file_title, R.string.share_refused_file_body),
            noticeOf(ShareOutcome.Refused, "https://r"),
        )
        assertNull(noticeOf(ShareOutcome.Staged("t"), "https://r"))
    }

    @Test
    fun `each share has its own notice`() {
        assertEquals(uploadNoticeTag("key-1"), uploadNoticeTag("key-1"))
        assertFalse(uploadNoticeTag("key-1") == uploadNoticeTag("key-2"))
    }
}
