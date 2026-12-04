package com.pickel.pickarecipe.server

import java.io.IOException
import java.security.cert.CertificateException
import javax.net.ssl.SSLHandshakeException
import kotlinx.coroutines.runBlocking
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class HandshakeClientTest {
    private val server = MockWebServer()
    private val client = HandshakeClient(appUserAgent(7))
    private val base get() = server.url("/recipes").toString()

    @Before
    fun setUp() = server.start()

    @After
    fun tearDown() = server.close()

    private fun reply(code: Int, body: String = "", location: String? = null): HandshakeResponse {
        server.enqueue(
            MockResponse.Builder().code(code).body(body).apply { location?.let { addHeader("Location", it) } }.build(),
        )
        return runBlocking { client.fetch(base) }
    }

    @Test
    fun sendsAnAnonymousGetUnderTheSubpath() {
        assertEquals(HandshakeResponse.Body("{}"), reply(200, "{}"))
        val request = server.takeRequest()
        assertEquals("GET", request.method)
        assertEquals("/recipes/api/app/handshake", request.url.encodedPath)
        assertEquals("PickARecipeApp/7 (android; bridge 4)", request.headers["User-Agent"])
        assertNull(request.headers["Cookie"])
        assertNull(request.headers["Authorization"])
    }

    @Test
    fun mapsStatusCodes() {
        assertEquals(HandshakeResponse.NotFound, reply(404, "<html>not found</html>"))
        assertEquals(HandshakeResponse.Failed(tls = false), reply(500))
        assertEquals(HandshakeResponse.TooLarge, reply(200, "x".repeat(HandshakeClient.MAX_BODY_BYTES.toInt() + 1)))
    }

    @Test
    fun doesNotFollowRedirects() {
        assertEquals(HandshakeResponse.Failed(tls = false), reply(302, location = "https://elsewhere.example/"))
        assertEquals(1, server.requestCount)
    }

    @Test
    fun mapsTransportFailures() {
        val url = base
        server.close()
        assertEquals(HandshakeResponse.Failed(tls = false), runBlocking { client.fetch(url) })
    }

    @Test
    fun recognisesTlsFailures() {
        assertTrue(isTlsFailure(SSLHandshakeException("untrusted")))
        assertTrue(isTlsFailure(IOException(CertificateException("expired"))))
        assertFalse(isTlsFailure(IOException("reset")))
    }
}
