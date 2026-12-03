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
import org.junit.Test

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

    private fun start() = runBlocking { importer.start(base, "https://example.com/r") }

    @Test
    fun `posts the link as JSON under the server's base path`() {
        reply(200, """{"job_id":"j-1","status":"queued"}""")
        assertEquals(ShareOutcome.Started("j-1"), start())
        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/recipes/api/jobs", request.url.encodedPath)
        assertEquals("""{"url":"https://example.com/r"}""", request.body?.utf8())
        assertEquals("application/json; charset=utf-8", request.headers["Content-Type"])
    }

    @Test
    fun `a trailing slash on the server is not doubled`() {
        reply(200, """{"job_id":"j-1"}""")
        runBlocking { importer.start("$base/", "https://example.com/r") }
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
    fun `busy or failing servers can be retried`() {
        for (code in listOf(408, 429, 500, 502, 503)) {
            reply(code)
            assertEquals("HTTP $code", ShareOutcome.Unreachable, start())
        }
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
        assertEquals(ShareOutcome.Refused, runBlocking { redirectless.start(base, "https://example.com/r") })
    }

    @Test
    fun `job ids`() {
        assertEquals("abc", jobIdOf("""{"job_id":"abc"}"""))
        assertNull(jobIdOf("""{"job_id":" "}"""))
        assertNull(jobIdOf("""["job_id"]"""))
        assertNull(jobIdOf(""))
    }
}
