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
    var opens = 0

    override fun size(uri: String) = sizes[uri]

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

    /** The check before each upload answers [me]; every other request takes the next of [replies]. */
    private val replies = ConcurrentLinkedQueue<MockResponse>()
    private val paths = CopyOnWriteArrayList<String>()
    private var me = MockResponse(200, body = "{}")
    private val meNext = ConcurrentLinkedQueue<MockResponse>()
    private val uploads get() = paths.count { it != ME }

    @Before
    fun setUp() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val path = request.url.encodedPath
                paths += path
                return if (path == ME) meNext.poll() ?: me else replies.poll() ?: MockResponse(599)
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
        while (true) server.takeRequest().takeIf { it.url.encodedPath != ME }?.let { return it }
    }

    private fun upload(video: Shared.Video, key: String = "key-12345") = runBlocking { importer.upload(base, video, key) }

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
        assertTrue(body.contains("name=\"video\"; filename=\"video\"\r\nContent-Type: application/octet-stream"))
        assertTrue(Regex("name=\"text\"\r\n(?:[^\r\n]+\r\n)*\r\nRecipe: https://example.com/r\r\n").containsMatchIn(body))
        assertTrue(Regex("name=\"title\"\r\n(?:[^\r\n]+\r\n)*\r\nShakshuka\r\n").containsMatchIn(body))
        assertTrue(body.contains("ftypisom"))
        assertEquals(1f, importer.progress.value)
    }

    @Test
    fun `a provider size over 300 MB is refused before anything is read or sent`() {
        files.endless["c://big"] = 10
        files.sizes["c://big"] = MAX_VIDEO_BYTES + 1
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLarge), upload(Shared.Video("c://big")))
        assertEquals(0, files.opens)
        assertEquals(0, server.requestCount)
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
    fun `an unknown size past the cap is refused after counting, without sending`() {
        files.endless["c://huge"] = MAX_VIDEO_BYTES + 1
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLarge), upload(Shared.Video("c://huge")))
        assertEquals(0, server.requestCount)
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
        assertEquals(ShareOutcome.Busy(5_000), videoOutcomeOf(409, "5", err("busy")))
        assertEquals(ShareOutcome.Busy(DEFAULT_BUSY_MILLIS), videoOutcomeOf(409, null, err("busy")))
        assertEquals(ShareOutcome.Failed(FileProblem.VideoTooLarge), videoOutcomeOf(413, null, err("too_large")))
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
    fun `only a video's upload holds the sheet open against stray taps and back`() {
        assertTrue(holdsOpen(ShareState.Working(Shared.Video("c://v"))))
        assertFalse(holdsOpen(ShareState.Working(Shared.Link("https://example.com/r"))))
        assertFalse(holdsOpen(ShareState.Working(Shared.Pdf("c://p"))))
        assertFalse(holdsOpen(ShareState.Confirm(Shared.Video("c://v"))))
        assertFalse(holdsOpen(ShareState.Unreachable(Shared.Video("c://v"))))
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
        assertEquals(ShareOutcome.Busy(1_000), upload(Shared.Video("c://nosize")))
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
    fun `closing the sheet stops counting a file of unknown size`() {
        files.endless["c://slow"] = Long.MAX_VALUE
        val job = CoroutineScope(Dispatchers.Default).launch { importer.upload(base, Shared.Video("c://slow"), "key-12345") }
        runBlocking { withTimeout(5_000) { while (files.opens < 2) Thread.sleep(5) } }
        job.cancel()
        runBlocking { withTimeout(5_000) { job.join() } }
        assertEquals(0, server.requestCount)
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
            { s, item, key -> importer.upload(s, item as Shared.Video, key) },
            newKey = { "key-share-${++minted}" },
            progress = importer.progress,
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
            val restored = ShareViewModel(video, lost, { session }, { s, item, key -> importer.upload(s, item as Shared.Video, key) })
            assertEquals(ShareState.Confirm(video), restored.state.value)
            assertEquals(2, uploads)
            reply(200, QUEUED)
            restored.confirm()
            assertEquals(ShareState.Started(video, base, "job-7"), restored.settle())
            assertEquals("key-share-1", takeUpload().headers["Idempotency-Key"])

            // Another account in use: back to Confirm, nothing uploaded.
            val other = Session(base, TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-other"))
            val bound = SavedStateHandle(mapOf(ShareViewModel.KEY_IDEMPOTENCY to "key-share-1", ShareViewModel.KEY_ACCOUNT to shareAccount(session)))
            val switched = ShareViewModel(video, bound, { other }, { s, item, key -> importer.upload(s, item as Shared.Video, key) })
            switched.confirm()
            assertEquals(ShareState.Confirm(video, switchedTo = base), switched.state.value)
            assertEquals(3, uploads)
        } finally {
            Dispatchers.resetMain()
        }
    }

    @Test
    fun `a video the provider says is too large is refused before the sheet asks`() {
        val vm = ShareViewModel(Shared.Video("c://v", size = MAX_VIDEO_BYTES + 1), SavedStateHandle(), { null }, { _, _, _ -> error("posted") })
        assertEquals(ShareState.Failed(FileProblem.VideoTooLarge), vm.state.value)
        val ok = ShareViewModel(Shared.Video("c://v", size = MAX_VIDEO_BYTES), SavedStateHandle(), { null }, { _, _, _ -> error("posted") })
        assertEquals(ShareState.Confirm(Shared.Video("c://v", size = MAX_VIDEO_BYTES)), ok.state.value)
    }

    @Test
    fun `a cheap authenticated check goes before the upload, on the same client`() {
        files.bytes["c://v"] = MP4
        reply(200, QUEUED)
        assertEquals(ShareOutcome.Started("job-7"), upload(Shared.Video("c://v")))
        assertEquals(listOf(ME, "/recipes/api/jobs/upload"), paths)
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
    fun `an upload that ends out of sight posts its outcome with the sheet's own text, one in sight does not`() {
        val video = Shared.Video("c://v")
        val working = ShareState.Working(video)
        fun end(now: ShareState, visible: Boolean = false, canNotify: Boolean = true) = uploadEnd(working, now, visible, canNotify)
        assertEquals(UploadEnd.Notify(UploadNotice.Started("https://r", "job-7")), end(ShareState.Started(video, "https://r", "job-7")))
        assertEquals(
            UploadEnd.Notify(UploadNotice.Ended(R.string.share_started_title, R.string.share_started_body)),
            end(ShareState.Started(video)),
        )
        assertEquals(
            UploadEnd.Notify(UploadNotice.Ended(R.string.share_unreachable_title, R.string.share_unreachable_body), keepListed = true),
            end(ShareState.Unreachable(video)),
        )
        // The sheet's Retry stays reachable from Recents; the notice's tap opens only the app.
        assertEquals(true, (end(ShareState.Busy(video)) as UploadEnd.Notify).keepListed)
        assertEquals(false, (end(ShareState.Failed(FileProblem.VideoUnreadable)) as UploadEnd.Notify).keepListed)
        assertEquals(
            UploadEnd.Notify(UploadNotice.Ended(R.string.share_too_large_title, R.string.share_proxy_too_large_body)),
            end(ShareState.Failed(FileProblem.ProxyTooLarge)),
        )
        assertNull(end(ShareState.Unreachable(video), visible = true))
        assertNull(uploadEnd(working, working, visible = false, canNotify = true))
        assertNull(uploadEnd(ShareState.Confirm(video), working, visible = false, canNotify = true))
        val link = Shared.Link("https://example.com/r")
        assertNull(uploadEnd(ShareState.Working(link), ShareState.Started(link, "https://r", "job-7"), visible = false, canNotify = true))
    }

    @Test
    fun `an outcome no notice can show keeps the task in Recents`() {
        val video = Shared.Video("c://v")
        val working = ShareState.Working(video)
        assertEquals(UploadEnd.KeepListed, uploadEnd(working, ShareState.Failed(FileProblem.VideoUnreadable), visible = false, canNotify = false))
        assertEquals(UploadEnd.KeepListed, uploadEnd(working, ShareState.Started(video, "https://r", "job-7"), visible = false, canNotify = false))
        // Another account is in use now: only the sheet can ask again.
        assertEquals(UploadEnd.KeepListed, uploadEnd(working, ShareState.Confirm(video, "https://other"), visible = false, canNotify = true))
        assertNull(uploadEnd(working, ShareState.Failed(FileProblem.VideoUnreadable), visible = true, canNotify = false))
    }

    @Test
    fun `each share has its own notice`() {
        assertEquals(uploadNoticeTag("key-1"), uploadNoticeTag("key-1"))
        assertFalse(uploadNoticeTag("key-1") == uploadNoticeTag("key-2"))
    }
}
