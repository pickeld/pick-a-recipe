package com.pickel.pickarecipe.share

import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.SocketEffect
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Assert.assertTrue
import org.junit.Test

private const val KEY = "0f8e2a4c-share-key"

class ShareImporterTest {
    private val server = MockWebServer()
    private val client = OkHttpClient.Builder().readTimeout(2, TimeUnit.SECONDS).retryOnConnectionFailure(false).build()
    private val importer = ShareImporter(client)
    private val base get() = server.url("/recipes").toString()

    @Before
    fun setUp() = server.start()

    @After
    fun tearDown() = server.close()

    private fun reply(code: Int, body: String = "") = server.enqueue(MockResponse.Builder().code(code).body(body).build())

    private fun start() = runBlocking { importer.start(base, "https://example.com/r", KEY) }

    @Test
    fun `posts the link as JSON under the server's base path`() {
        reply(200, """{"job_id":"j-1","status":"queued"}""")
        assertEquals(ShareOutcome.Started("j-1"), start())
        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/recipes/api/jobs", request.url.encodedPath)
        assertEquals("""{"url":"https://example.com/r"}""", request.body?.utf8())
        assertEquals("application/json; charset=utf-8", request.headers["Content-Type"])
        assertEquals(KEY, request.headers["Idempotency-Key"])
    }

    @Test
    fun `a trailing slash on the server is not doubled`() {
        reply(200, """{"job_id":"j-1"}""")
        runBlocking { importer.start("$base/", "https://example.com/r", KEY) }
        assertEquals("/recipes/api/jobs", server.takeRequest().url.encodedPath)
    }

    @Test
    fun `an answer without a job id is refused`() {
        reply(200, """{"status":"queued"}""")
        assertEquals(ShareOutcome.Refused, start())
        reply(200, """{"job_id":7}""")
        assertEquals(ShareOutcome.Refused, start())
        reply(200, "not json")
        assertEquals(ShareOutcome.Refused, start())
    }

    @Test
    fun `a 401 means signed out`() {
        reply(401, """{"error":"Authentication required"}""")
        assertEquals(ShareOutcome.SignedOut, start())
    }

    @Test
    fun `a 400 is refused`() {
        reply(400, """{"error":"No link found in the shared text"}""")
        assertEquals(ShareOutcome.Refused, start())
    }

    @Test
    fun `failing servers can be retried`() {
        for (code in listOf(408, 429, 500, 502, 503)) {
            reply(code)
            assertEquals("HTTP $code", ShareOutcome.Unreachable, start())
        }
    }

    private fun replyAfter(code: Int, retryAfter: String) =
        server.enqueue(MockResponse.Builder().code(code).addHeader("Retry-After", retryAfter).body("{}").build())

    @Test
    fun `a busy server's Retry-After is the wait`() {
        replyAfter(409, "5")
        assertEquals(ShareOutcome.Busy(5_000), start())
        replyAfter(429, "37")
        assertEquals(ShareOutcome.Busy(37_000), start())
        replyAfter(503, "60")
        assertEquals(ShareOutcome.Busy(60_000), start())
    }

    @Test
    fun `a 409 without Retry-After waits the server's usual 5 s`() {
        reply(409)
        assertEquals(ShareOutcome.Busy(DEFAULT_BUSY_MILLIS), start())
    }

    @Test
    fun `Retry-After values`() {
        assertEquals(0L, retryAfterMillis("0"))
        assertEquals(5_000L, retryAfterMillis(" 5 "))
        assertEquals(MAX_RETRY_AFTER_MILLIS, retryAfterMillis("86400"))
        assertNull(retryAfterMillis(null))
        assertNull(retryAfterMillis("-1"))
        assertNull(retryAfterMillis("Wed, 21 Oct 2026 07:28:00 GMT"))
    }

    @Test
    fun `new keys fit the server's pattern and differ`() {
        val keys = List(20) { newIdempotencyKey() }
        keys.forEach { assertTrue(it, Regex("[A-Za-z0-9_-]{8,128}").matches(it)) }
        assertEquals(keys.size, keys.toSet().size)
    }

    @Test
    fun `no answer can be retried`() {
        server.enqueue(MockResponse.Builder().onResponseStart(SocketEffect.ShutdownConnection).build())
        assertEquals(ShareOutcome.Unreachable, start())
    }

    @Test
    fun `a redirect is not followed`() {
        server.enqueue(MockResponse.Builder().code(302).addHeader("Location", "https://elsewhere.example/").build())
        val redirectless = ShareImporter(client.newBuilder().followRedirects(false).build())
        assertEquals(ShareOutcome.Refused, runBlocking { redirectless.start(base, "https://example.com/r", KEY) })
    }

    @Test
    fun `job ids`() {
        assertEquals("abc", jobIdOf("""{"job_id":"abc"}"""))
        assertNull(jobIdOf("""{"job_id":" "}"""))
        assertNull(jobIdOf("""["job_id"]"""))
        assertNull(jobIdOf(""))
    }
}
