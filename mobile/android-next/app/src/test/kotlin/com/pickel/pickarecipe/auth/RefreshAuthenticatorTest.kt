package com.pickel.pickarecipe.auth

import java.io.IOException
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.CyclicBarrier
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import mockwebserver3.SocketEffect
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private val OLD = TokenPair("SYNTHETIC-old-access", "SYNTHETIC-refresh-1")
private val NEW = TokenPair("SYNTHETIC-new-access", "SYNTHETIC-refresh-2")
private val LATE = TokenPair("SYNTHETIC-late-access", "SYNTHETIC-late-refresh")
private val ACCOUNT_B = TokenPair("SYNTHETIC-b-access", "SYNTHETIC-b-refresh")

internal typealias MockReply = (RecordedRequest) -> MockResponse

private fun status(code: Int, vararg headers: Pair<String, String>): MockReply = {
    MockResponse.Builder().code(code).apply { headers.forEach { (k, v) -> addHeader(k, v) } }.build()
}

private fun pair(tokens: TokenPair): MockReply = {
    MockResponse(
        200,
        body = """{"access_token":"${tokens.accessToken}","refresh_token":"${tokens.refreshToken}","token_type":"Bearer","expires_in":900}""",
    )
}

/** Signals [arrived], then answers with [then] once [release] opens. */
private fun held(arrived: CountDownLatch, release: CountDownLatch, then: MockReply): MockReply = {
    arrived.countDown()
    assertTrue(release.await(10, TimeUnit.SECONDS))
    then(it)
}

/** Flutter's auth_interceptor_test, one test per group, plus the Android-only cases. */
class RefreshAuthenticatorTest {
    private val harnesses = mutableListOf<Harness>()

    @After
    fun tearDown() = harnesses.forEach(Harness::close)

    private fun harness(refreshTimeoutMillis: Long = 10_000, extra: OkHttpClient.Builder.(Harness) -> Unit = {}) =
        Harness(refreshTimeoutMillis, extra).also(harnesses::add)

    private class Harness(refreshTimeoutMillis: Long, extra: OkHttpClient.Builder.(Harness) -> Unit) {
        val server = MockWebServer()
        val sessions = MemorySessions()
        private val routes = mutableMapOf<String, ArrayDeque<MockReply>>()
        val requests = CopyOnWriteArrayList<RecordedRequest>()
        val events = CopyOnWriteArrayList<SignedOut>()
        private val bare = bareAuthClient().newBuilder().callTimeout(refreshTimeoutMillis, TimeUnit.MILLISECONDS).build()
        val api = AuthApi("PickARecipeApp/7 (android; bridge 1)", null, bare)
        val manager = SessionManager(sessions, MemoryPending(), api)
        private val scope = CoroutineScope(Dispatchers.Unconfined)
        val client = authorizedClient(OkHttpClient.Builder().apply { extra(this@Harness) }.build(), manager, api)
        val base: String

        init {
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    requests += request
                    val queue = synchronized(routes) { routes[request.url.encodedPath] } ?: return MockResponse(404)
                    return synchronized(queue) { if (queue.size > 1) queue.removeFirst() else queue.first() }(request)
                }
            }
            server.start()
            base = server.url("/recipes").toString()
            scope.launch { manager.signedOut.collect { events += it } }
        }

        /** Replies for [path] in order; the last one repeats. */
        fun on(path: String, vararg replies: MockReply) = synchronized(routes) { routes["/recipes$path"] = ArrayDeque(replies.toList()) }

        fun seed(tokens: TokenPair = OLD) = runBlocking {
            sessions.value = Session(base, tokens)
            manager.selectServer(base)
            manager.load()
        }

        /** The status, or the exception the call failed with. */
        fun call(path: String = ME_PATH, post: Boolean = false, url: String = "$base$path"): Any = try {
            val builder = Request.Builder().url(url)
            if (post) builder.post("{}".toRequestBody())
            client.newCall(builder.build()).execute().use { it.code }
        } catch (e: IOException) {
            e
        }

        fun calls(path: String) = requests.count { it.url.encodedPath == "/recipes$path" }

        fun bearers() = requests.map { it.headers["Authorization"] }

        fun refreshBodies() = requests.filter { it.url.encodedPath.endsWith(REFRESH_PATH) }.map { it.body!!.utf8() }

        fun signInAs(tokens: TokenPair) = runBlocking {
            manager.signOut(remote = false)
            manager.install(manager.beginSignIn(base), tokens)
        }

        fun close() {
            scope.cancel()
            server.close()
        }
    }

    @Test
    fun attachesTheBearer() {
        val h = harness().apply { seed(); on(ME_PATH, status(200)) }
        assertEquals(200, h.call())
        assertEquals(listOf("Bearer ${OLD.accessToken}"), h.bearers())
    }

    @Test
    fun sendsNoAuthorizationWithoutASession() {
        val h = harness().apply { runBlocking { manager.selectServer(base) }; on(ME_PATH, status(401)) }
        assertEquals(401, h.call())
        assertEquals(listOf(null), h.bearers())
        assertEquals(0, h.calls(REFRESH_PATH))
    }

    @Test
    fun a401RotatesPersistsAndThenReplays() {
        val h = harness().apply { seed() }
        val generation = h.manager.state.value.generation
        var storedAtReplay: TokenPair? = null
        h.on(ME_PATH, status(401), { storedAtReplay = h.sessions.value?.pair; status(200)(it) })
        h.on(REFRESH_PATH, pair(NEW))
        assertEquals(200, h.call())
        assertEquals(NEW, storedAtReplay)
        assertEquals(listOf("Bearer ${OLD.accessToken}", null, "Bearer ${NEW.accessToken}"), h.bearers())
        assertEquals(generation, h.manager.state.value.generation)
        assertEquals(emptyList<SignedOut>(), h.events)
    }

    @Test
    fun theRefreshCarriesNoBearer() {
        val h = harness().apply { seed(); on(ME_PATH, status(401), status(200)); on(REFRESH_PATH, pair(NEW)) }
        h.call()
        val refresh = h.requests.single { it.url.encodedPath.endsWith(REFRESH_PATH) }
        assertNull(refresh.headers["Authorization"])
        assertEquals(listOf("""{"refresh_token":"${OLD.refreshToken}"}"""), h.refreshBodies())
    }

    @Test
    fun aRefusedRefreshClearsSignalsOnceAndReplaysNothing() {
        for (refusal in listOf(400, 401)) {
            val h = harness().apply { seed(); on(ME_PATH, status(401)); on(REFRESH_PATH, status(refusal)) }
            assertEquals("$refusal", 401, h.call())
            assertNull(h.sessions.value)
            assertEquals(listOf(SignedOut.Reason.Expired), h.events.map { it.reason })
            assertEquals(1, h.calls(ME_PATH))
            assertEquals(0, h.calls(LOGOUT_PATH))
        }
    }

    @Test
    fun aTimeoutA503OrAMalformed200KeepsThePairAndReportsTheRefresh() {
        val failures = mapOf<String, MockReply>(
            "timeout" to { MockResponse.Builder().onResponseStart(SocketEffect.Stall).build() },
            "503" to status(503),
            "malformed 200" to { MockResponse(200, body = """{"nope":1}""") },
        )
        for ((name, failure) in failures) {
            val h = harness(refreshTimeoutMillis = 500).apply { seed(); on(ME_PATH, status(401)); on(REFRESH_PATH, failure) }
            assertTrue(name, h.call() is RefreshFailedException)
            assertEquals(name, OLD, h.sessions.value?.pair)
            assertEquals(name, emptyList<SignedOut>(), h.events)
        }
    }

    @Test
    fun aLostRefreshAnswerIsRetriedWithTheSameToken() {
        val h = harness().apply { seed() }
        h.on(ME_PATH, status(401), status(401), status(200))
        h.on(REFRESH_PATH, { MockResponse.Builder().onResponseStart(SocketEffect.ShutdownConnection).build() }, pair(NEW))
        assertTrue(h.call() is RefreshFailedException)
        assertEquals(200, h.call())
        assertEquals(List(2) { """{"refresh_token":"${OLD.refreshToken}"}""" }, h.refreshBodies())
        assertEquals(NEW, h.sessions.value?.pair)
        assertEquals(emptyList<SignedOut>(), h.events)
    }

    @Test
    fun logoutCarriesNoBearerAndItsRefusalIsNotRetried() {
        val h = harness().apply { seed(); on(LOGOUT_PATH, status(401)) }
        assertEquals(401, h.call(LOGOUT_PATH, post = true))
        assertEquals(listOf(null), h.bearers())
        assertEquals(0, h.calls(REFRESH_PATH))
        assertEquals(emptyList<SignedOut>(), h.events)
    }

    @Test
    fun aWrongPassword401SpendsNoRefreshToken() {
        val h = harness().apply { seed(); on(LOGIN_PATH, status(401)) }
        assertEquals(401, h.call(LOGIN_PATH, post = true))
        assertEquals(listOf(null), h.bearers())
        assertEquals(0, h.calls(REFRESH_PATH))
        assertEquals(OLD, h.sessions.value?.pair)
    }

    @Test
    fun aRefreshAnsweringAfterSignOutCannotRestoreThePair() {
        val arrived = CountDownLatch(1)
        val release = CountDownLatch(1)
        val h = harness().apply { seed(); on(ME_PATH, status(401)); on(REFRESH_PATH, held(arrived, release, pair(LATE))); on(LOGOUT_PATH, status(204)) }
        var result: Any? = null
        val request = thread { result = h.call() }
        assertTrue(arrived.await(10, TimeUnit.SECONDS))
        runBlocking { h.manager.signOut(remote = false) }
        release.countDown()
        request.join()
        assertTrue(result is SessionChangedException)
        assertNull(h.sessions.value)
        assertNull(h.manager.state.value.session)
        assertEquals(1, h.calls(ME_PATH))
        assertTrue(h.requests.any { it.url.encodedPath.endsWith(LOGOUT_PATH) && LATE.refreshToken in it.body!!.utf8() })
    }

    @Test
    fun aHeldRefreshAfterAnotherAccountSignedInNeitherClearsNorBorrowsIt() {
        for (answer in listOf(status(401), pair(LATE))) {
            val arrived = CountDownLatch(1)
            val release = CountDownLatch(1)
            val h = harness().apply { seed(); on(ME_PATH, status(401), status(200)); on(REFRESH_PATH, held(arrived, release, answer)); on(LOGOUT_PATH, status(204)) }
            var result: Any? = null
            val request = thread { result = h.call() }
            assertTrue(arrived.await(10, TimeUnit.SECONDS))
            h.signInAs(ACCOUNT_B)
            release.countDown()
            request.join()
            assertTrue(result is SessionChangedException)
            assertEquals(1, h.calls(ME_PATH))
            assertTrue(h.bearers().none { it == "Bearer ${ACCOUNT_B.accessToken}" })
            assertEquals(ACCOUNT_B, h.sessions.value?.pair)
            assertEquals(ACCOUNT_B, h.manager.state.value.session?.pair)
            assertTrue(h.events.none { it.reason == SignedOut.Reason.Expired })
        }
    }

    @Test
    fun aDelayed401AfterReplacementSpendsNoneOfTheNewTokens() {
        val arrived = CountDownLatch(1)
        val release = CountDownLatch(1)
        val h = harness().apply { seed(); on(ME_PATH, held(arrived, release, status(401))); on(REFRESH_PATH, pair(LATE)) }
        var result: Any? = null
        val request = thread { result = h.call() }
        assertTrue(arrived.await(10, TimeUnit.SECONDS))
        h.signInAs(ACCOUNT_B)
        release.countDown()
        request.join()
        assertTrue(result is SessionChangedException)
        assertEquals(0, h.calls(REFRESH_PATH))
        assertEquals(ACCOUNT_B, h.sessions.value?.pair)
        assertTrue(h.events.none { it.reason == SignedOut.Reason.Expired })
    }

    @Test
    fun a401IsReplayedAtMostOnceAndThenEndsTheSession() {
        val h = harness().apply { seed(); on(ME_PATH, status(401)); on(REFRESH_PATH, pair(NEW)) }
        assertEquals(401, h.call())
        assertEquals(2, h.calls(ME_PATH))
        assertEquals(1, h.calls(REFRESH_PATH))
        assertNull(h.sessions.value)
        assertEquals(listOf(SignedOut.Reason.Expired), h.events.map { it.reason })
    }

    @Test
    fun parallel401sSpendASingleRefreshToken() {
        val barrier = CyclicBarrier(3)
        val h = harness().apply { seed() }
        h.on(ME_PATH, {
            if (it.headers["Authorization"] == "Bearer ${OLD.accessToken}") {
                barrier.await(10, TimeUnit.SECONDS)
                MockResponse(401)
            } else {
                MockResponse(200)
            }
        })
        h.on(REFRESH_PATH, pair(NEW))
        val results = CopyOnWriteArrayList<Any>()
        List(3) { thread { results += h.call() } }.forEach(Thread::join)
        assertEquals(listOf(200, 200, 200), results)
        assertEquals(1, h.calls(REFRESH_PATH))
    }

    @Test
    fun non401FailuresPassThroughUntouched() {
        val h = harness().apply { seed(); on(ME_PATH, status(500)) }
        assertEquals(500, h.call())
        assertEquals(0, h.calls(REFRESH_PATH))
        assertEquals(OLD, h.sessions.value?.pair)
        assertEquals(emptyList<SignedOut>(), h.events)
    }

    @Test
    fun theBearerGoesOnlyToTheSelectedServerAndBasePath() {
        val other = MockWebServer().apply { start() }
        try {
            other.enqueue(MockResponse(200))
            val h = harness().apply { seed(); on(ME_PATH, status(200)) }
            assertEquals(200, h.call(url = other.url(ME_PATH).toString()))
            assertNull(other.takeRequest().headers["Authorization"])
            listOf("/other$ME_PATH", "/recipes2$ME_PATH").forEach { h.call(url = h.server.url(it).toString()) }
            runBlocking { h.manager.selectServer(h.server.url("/other").toString()) }
            h.call()
            assertEquals(listOf(null, null, null), h.bearers())
        } finally {
            other.close()
        }
    }

    @Test
    fun aFailedDiskWriteReleasesNoReplay() {
        val h = harness().apply { seed(); on(ME_PATH, status(401), status(200)); on(REFRESH_PATH, pair(NEW)) }
        h.sessions.failWrites = true
        assertTrue(h.call() is RefreshFailedException)
        assertEquals(1, h.calls(ME_PATH))
        assertEquals(OLD, h.sessions.value?.pair)
        assertEquals(OLD, h.manager.state.value.session?.pair)
    }

    @Test
    fun aSignOutBetweenRefreshAndReplayStopsTheReplay() {
        val h = harness(extra = { harness ->
            addNetworkInterceptor { chain ->
                if (chain.request().header("Authorization") == "Bearer ${NEW.accessToken}") {
                    runBlocking { harness.manager.signOut(remote = false) }
                }
                chain.proceed(chain.request())
            }
        })
        h.seed()
        h.on(ME_PATH, status(401), status(200))
        h.on(REFRESH_PATH, pair(NEW))
        assertTrue(h.call() is SessionChangedException)
        assertEquals(1, h.calls(ME_PATH))
    }

    @Test
    fun authorizedCallsFollowNoRedirect() {
        val h = harness().apply { seed(); on(ME_PATH, status(302, "Location" to "https://elsewhere.example.test/")) }
        assertEquals(302, h.call())
        assertEquals(1, h.requests.size)
    }
}
