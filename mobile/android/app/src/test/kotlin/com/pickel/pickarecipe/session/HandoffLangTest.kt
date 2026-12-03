package com.pickel.pickarecipe.session

import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.runBlocking
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test

class HandoffLangTest {
    private val server = MockWebServer()
    private val base get() = server.url("/recipes").toString()

    private val session = object : SessionAccess {
        override val server get() = base
        override val generation get() = 1L
        override fun authorizedClient() = OkHttpClient()
        override val signedOut = emptyFlow<Unit>()
        override suspend fun signOut() = Unit
    }

    @Before
    fun setUp() = server.start()

    @After
    fun tearDown() = server.close()

    @Test
    fun addsOneLangToNext() {
        assertEquals("/?lang=he", withLang("/", "he"))
        assertEquals("/library/1?tab=a&lang=he", withLang("/library/1?tab=a", "he"))
        assertEquals("/library?x=1&lang=en#top", withLang("/library?lang=he&x=1#top", "en"))
        assertEquals("/library?lang=he", withLang("/library?lang=he", "he"))
        // `language=` is another parameter.
        assertEquals("/a?language=x&lang=en", withLang("/a?language=x", "en"))
        assertEquals("/a?lang=he&x", withLang("/a?lang=he&x", null))
    }

    @Test
    fun theMintedNextCarriesOneLangAndTheCodeIsUntouched() {
        val handoff = WebSessionHandoff(session, clock = { 0L }, sleep = {}, lang = { "he" })
        server.enqueue(MockResponse.Builder().code(200).body("""{"code":"c-1"}""").build())
        val url = runBlocking { handoff.prepareFirstLoad(base, "/library?x=1") }!!.url.toHttpUrl()
        assertEquals("/library?x=1&lang=he", url.queryParameter("next"))
        assertEquals("c-1", url.queryParameter("code"))
        assertEquals(listOf("code", "next"), url.queryParameterNames.toList())

        // A path remembered from an earlier handoff already has a lang: still one.
        server.enqueue(MockResponse.Builder().code(200).body("""{"code":"c-2"}""").build())
        val again = runBlocking { handoff.prepareFirstLoad(base, "/library?x=1&lang=en") }!!.url.toHttpUrl()
        assertEquals("/library?x=1&lang=he", again.queryParameter("next"))
        assertEquals("c-2", again.queryParameter("code"))
    }
}
