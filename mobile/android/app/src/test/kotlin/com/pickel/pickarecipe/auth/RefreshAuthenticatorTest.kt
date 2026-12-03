package com.pickel.pickarecipe.auth

import java.io.IOException
import java.io.InterruptedIOException
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.CyclicBarrier
import java.util.concurrent.TimeUnit
import java.util.concurrent.locks.Condition
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.thread
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.job
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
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
import org.junit.Assert.assertFalse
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

/**
 * Ported from the former Flutter app's auth_interceptor_test, one test per group, plus the
 * Android-only cases.
 */
class RefreshAuthenticatorTest {
    private val harnesses = mutableListOf<Harness>()
    private val seen = CopyOnWriteArrayList<String?>()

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
        val revokes = CoroutineScope(Dispatchers.IO + SupervisorJob())
        val client = authorizedClient(OkHttpClient.Builder().apply { extra(this@Harness) }.build(), manager, api, revokes)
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
        fun call(path: String = ME_PATH, post: Boolean = false, url: String = "$base$path", via: OkHttpClient = client): Any = try {
            val builder = Request.Builder().url(url)
            if (post) builder.post("{}".toRequestBody())
            via.newCall(builder.build()).execute().use { it.code }
        } catch (e: IOException) {
            e
        }

        /** Waits for the background revokes of late pairs. */
        fun settle() = runBlocking { revokes.coroutineContext.job.children.toList().joinAll() }

        fun calls(path: String) = requests.count { it.url.encodedPath == "/recipes$path" }

        fun bearers() = requests.map { it.headers["Authorization"] }

        fun refreshBodies() = requests.filter { it.url.encodedPath.endsWith(REFRESH_PATH) }.map { it.body!!.utf8() }

        fun signInAs(tokens: TokenPair) = runBlocking {
            manager.signOut(remote = false)
            manager.install(manager.beginSignIn(base), tokens)
        }

        fun close() {
            scope.cancel()
            revokes.cancel()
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
        h.settle()
        assertTrue(result is SessionChangedException)
        assertNull(h.sessions.value)
        assertNull(h.manager.state.value.session)
        assertEquals(1, h.calls(ME_PATH))
        assertTrue(h.requests.any { it.url.encodedPath.endsWith(LOGOUT_PATH) && LATE.refreshToken in it.body!!.utf8() })
    }

    @Test
    fun aLateRotationAfterASwitchAndSignOutIsDroppedUnsent() {
        val arrived = CountDownLatch(1)
        val release = CountDownLatch(1)
        val h = harness().apply { seed(); on(ME_PATH, status(401)); on(REFRESH_PATH, held(arrived, release, pair(LATE))); on(LOGOUT_PATH, status(204)) }
        var result: Any? = null
        val request = thread { result = h.call() }
        assertTrue(arrived.await(10, TimeUnit.SECONDS))
        runBlocking { h.manager.selectServer(h.server.url("/other").toString()); h.manager.signOut(remote = false) }
        release.countDown()
        request.join()
        h.settle()
        assertTrue(result is SessionChangedException)
        assertEquals(0, h.calls(LOGOUT_PATH))
    }

    /**
     * Stops [held] at the flight lock, after it read the snapshot, until [go]
     * opens. [waiting] opens when a joiner starts waiting for a flight.
     */
    private class GateLock : ReentrantLock() {
        @Volatile var held: Thread? = null
        val arrived = CountDownLatch(1)
        val go = CountDownLatch(1)
        val waiting = CountDownLatch(1)

        override fun lock() {
            if (Thread.currentThread() === held) {
                arrived.countDown()
                assertTrue(go.await(10, TimeUnit.SECONDS))
            }
            super.lock()
        }

        override fun newCondition(): Condition {
            val condition = super.newCondition()
            return object : Condition by condition {
                override fun awaitNanos(nanosTimeout: Long): Long {
                    waiting.countDown()
                    return condition.awaitNanos(nanosTimeout)
                }
            }
        }
    }

    private fun gatedClient(h: Harness, gate: GateLock) = OkHttpClient.Builder()
        .addInterceptor(BearerInterceptor { h.manager.state.value })
        .addNetworkInterceptor(SessionReplayGuard { h.manager.state.value })
        .authenticator(RefreshAuthenticator(h.manager, h.api, h.revokes, gate))
        .build()

    @Test
    fun aCallerThatSawThePairBeforeARotationReplaysWithoutASecondRefresh() {
        val h = harness().apply { seed(); on(REFRESH_PATH, pair(NEW)); on(LOGOUT_PATH, status(204)) }
        h.on(ME_PATH, { MockResponse(if (it.headers["Authorization"] == "Bearer ${OLD.accessToken}") 401 else 200) })
        val gate = GateLock()
        val client = gatedClient(h, gate)
        val write = Hold().also { h.sessions.holdNextWrite = it }
        val results = CopyOnWriteArrayList<Any>()
        val a = thread { results += h.call(via = client) }
        runBlocking { withTimeout(10_000) { write.entered.await() } }
        val b = thread(start = false) { results += h.call(via = client) }
        gate.held = b
        b.start()
        assertTrue(gate.arrived.await(10, TimeUnit.SECONDS))
        write.release.complete(Unit)
        a.join()
        gate.go.countDown()
        b.join()
        h.settle()
        assertEquals(listOf(200, 200), results)
        assertEquals(1, h.calls(REFRESH_PATH))
        assertEquals(0, h.calls(LOGOUT_PATH))
        assertEquals(NEW, h.sessions.value?.pair)
    }

    @Test
    fun twoFlightsForOneSessionNeverRevokeItsRotatedFamily() {
        val replies = CyclicBarrier(2)
        val h = harness().apply { seed(); on(LOGOUT_PATH, status(204)) }
        h.on(ME_PATH, { MockResponse(if (it.headers["Authorization"] == "Bearer ${OLD.accessToken}") 401 else 200) })
        // Both spend the same token; the server's grace window gives both the same new pair.
        h.on(REFRESH_PATH, { replies.await(10, TimeUnit.SECONDS); pair(NEW)(it) })
        val separate = authorizedClient(OkHttpClient(), h.manager, h.api, h.revokes)
        val results = CopyOnWriteArrayList<Any>()
        listOf(h.client, separate).map { thread { results += h.call(via = it) } }.forEach(Thread::join)
        h.settle()
        assertEquals(listOf(200, 200), results)
        assertEquals(2, h.calls(REFRESH_PATH))
        assertEquals(0, h.calls(LOGOUT_PATH))
        assertEquals(NEW, h.sessions.value?.pair)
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

    /** Answers the first call 401 only after [between] ran; [seen] records every bearer that reached the network. */
    private fun delayed401(between: (Harness) -> Unit): Harness {
        val arrived = CountDownLatch(1)
        val release = CountDownLatch(1)
        val h = harness(extra = { addNetworkInterceptor { chain -> seen += chain.request().header("Authorization"); chain.proceed(chain.request()) } })
        h.seed()
        h.on(ME_PATH, held(arrived, release, status(401)))
        h.on(REFRESH_PATH, pair(LATE))
        var result: Any? = null
        val request = thread { result = h.call() }
        assertTrue(arrived.await(10, TimeUnit.SECONDS))
        between(h)
        release.countDown()
        request.join()
        assertTrue(result is SessionChangedException)
        assertEquals(0, h.calls(REFRESH_PATH))
        return h
    }

    @Test
    fun aDelayed401AfterReplacementSpendsNoneOfTheNewTokens() {
        val h = delayed401 { it.signInAs(ACCOUNT_B) }
        assertTrue(seen.none { it == "Bearer ${ACCOUNT_B.accessToken}" })
        assertEquals(ACCOUNT_B, h.sessions.value?.pair)
        assertTrue(h.events.none { it.reason == SignedOut.Reason.Expired })
    }

    @Test
    fun aDelayed401AfterAServerSwitchSpendsNoRefresh() {
        val h = delayed401 { runBlocking { it.manager.selectServer("https://b.example.test") } }
        assertEquals(OLD, h.sessions.value?.pair)
    }

    @Test
    fun aRefusedReplayWithAPairRotatedMeanwhileKeepsItWithoutARefresh() {
        val arrived = CountDownLatch(1)
        val release = CountDownLatch(1)
        val h = harness().apply { seed(); on(ME_PATH, held(arrived, release, status(401)), status(401)) }
        var result: Any? = null
        val request = thread { result = h.call() }
        assertTrue(arrived.await(10, TimeUnit.SECONDS))
        runBlocking { h.manager.replace(h.manager.state.value, NEW) }
        release.countDown()
        request.join()
        assertTrue(result is RefreshFailedException)
        assertEquals(listOf("Bearer ${OLD.accessToken}", "Bearer ${NEW.accessToken}"), h.bearers())
        assertEquals(0, h.calls(REFRESH_PATH))
        assertEquals(NEW, h.sessions.value?.pair)
        assertEquals(emptyList<SignedOut>(), h.events)
    }

    @Test
    fun aRotationWhileTheReplayIsOutKeepsTheSession() {
        val newer = TokenPair("SYNTHETIC-newer-access", "SYNTHETIC-refresh-3")
        val h = harness(extra = { harness ->
            addNetworkInterceptor { chain ->
                if (chain.request().header("Authorization") == "Bearer ${NEW.accessToken}") {
                    runBlocking { harness.manager.replace(harness.manager.state.value, newer) }
                }
                chain.proceed(chain.request())
            }
        })
        h.seed()
        h.on(ME_PATH, status(401))
        h.on(REFRESH_PATH, pair(NEW))
        assertTrue(h.call() is RefreshFailedException)
        assertEquals(newer, h.sessions.value?.pair)
        assertEquals(emptyList<SignedOut>(), h.events)
    }

    @Test
    fun okHttpsOwnRetryBeforeA401IsNotAReplay() {
        for (first in listOf(status(408), status(503, "Retry-After" to "0"))) {
            val h = harness().apply { seed(); on(ME_PATH, first, status(401), status(200)); on(REFRESH_PATH, pair(NEW)) }
            assertEquals(200, h.call())
            assertEquals(3, h.calls(ME_PATH))
            assertEquals(1, h.calls(REFRESH_PATH))
            assertEquals(NEW, h.sessions.value?.pair)
            assertEquals(emptyList<SignedOut>(), h.events)
        }
    }

    @Test
    fun aFailedClearAfterARefusalIsAFailedRefresh() {
        val h = harness().apply { seed(); on(ME_PATH, status(401)); on(REFRESH_PATH, status(401)) }
        h.sessions.failClears = true
        assertTrue(h.call() is RefreshFailedException)
    }

    @Test
    fun a401IsReplayedAtMostOnceAndOnlyARefusedRefreshEndsTheSession() {
        val h = harness().apply { seed(); on(ME_PATH, status(401)); on(REFRESH_PATH, pair(NEW), status(401)) }
        assertTrue(h.call() is RefreshFailedException)
        assertEquals(2, h.calls(ME_PATH))
        assertEquals(1, h.calls(REFRESH_PATH))
        assertEquals(NEW, h.sessions.value?.pair)
        assertEquals(emptyList<SignedOut>(), h.events)

        assertEquals(401, h.call())
        assertEquals(listOf(OLD, NEW).map { """{"refresh_token":"${it.refreshToken}"}""" }, h.refreshBodies())
        assertNull(h.sessions.value)
        assertEquals(listOf(SignedOut.Reason.Expired), h.events.map { it.reason })
    }

    /** Seeds [h] and holds a first caller's refresh at the server until the returned latch opens. */
    private fun holdAFlight(h: Harness, via: OkHttpClient = h.client): Pair<CountDownLatch, () -> Any?> {
        val arrived = CountDownLatch(1)
        val release = CountDownLatch(1)
        h.seed()
        h.on(ME_PATH, { MockResponse(if (it.headers["Authorization"] == "Bearer ${OLD.accessToken}") 401 else 200) })
        h.on(REFRESH_PATH, held(arrived, release, pair(NEW)))
        var owner: Any? = null
        val first = thread { owner = h.call(via = via) }
        assertTrue(arrived.await(10, TimeUnit.SECONDS))
        return release to { first.join(); owner }
    }

    @Test
    fun aWaitingJoinerReplaysAsSoonAsTheFlightLands() {
        val h = harness()
        val gate = GateLock()
        val client = gatedClient(h, gate)
        val (release, owner) = holdAFlight(h, client)
        var joined: Any? = null
        val second = thread { joined = h.call(via = client) }
        assertTrue(gate.waiting.await(10, TimeUnit.SECONDS))
        release.countDown()
        second.join(10_000)
        assertFalse(second.isAlive)
        assertEquals(200, joined)
        assertEquals(200, owner())
        assertEquals(1, h.calls(REFRESH_PATH))
    }

    @Test
    fun aJoinerGivesUpAtItsOwnCallDeadlineWithoutStoppingTheFlight() {
        val h = harness()
        val (release, owner) = holdAFlight(h)
        var joined: Any? = null
        val second = thread { joined = h.call(via = h.client.newBuilder().callTimeout(500, TimeUnit.MILLISECONDS).build()) }
        second.join(10_000)
        assertFalse(second.isAlive)
        assertTrue(joined is InterruptedIOException)
        release.countDown()
        assertEquals(200, owner())
        assertEquals(1, h.calls(REFRESH_PATH))
        assertEquals(NEW, h.sessions.value?.pair)
    }

    @Test
    fun aCancelledJoinerStopsWaitingWithoutStoppingTheFlight() {
        val h = harness()
        val gate = GateLock()
        val client = gatedClient(h, gate)
        val (release, owner) = holdAFlight(h, client)
        val call = client.newCall(Request.Builder().url("${h.base}$ME_PATH").build())
        var joined: Any? = null
        val second = thread(start = false) {
            joined = try {
                call.execute().use { it.code }
            } catch (e: IOException) {
                e
            }
        }
        gate.held = second
        second.start()
        assertTrue(gate.arrived.await(10, TimeUnit.SECONDS))
        call.cancel()
        gate.go.countDown()
        second.join(10_000)
        assertFalse(second.isAlive)
        assertEquals("Canceled", (joined as IOException).message)
        release.countDown()
        assertEquals(200, owner())
        assertEquals(1, h.calls(REFRESH_PATH))
        assertEquals(NEW, h.sessions.value?.pair)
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

    /** Runs [between] as the refreshed replay heads for the network; the replay must not reach it. */
    private fun assertReplayStopped(between: (Harness) -> Unit) {
        val h = harness(extra = { harness ->
            addNetworkInterceptor { chain ->
                if (chain.request().header("Authorization") == "Bearer ${NEW.accessToken}") between(harness)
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
    fun aSignOutBetweenRefreshAndReplayStopsTheReplay() = assertReplayStopped { runBlocking { it.manager.signOut(remote = false) } }

    @Test
    fun anotherSignInBetweenRefreshAndReplayStopsTheReplay() = assertReplayStopped { it.signInAs(ACCOUNT_B) }

    @Test
    fun aServerSwitchBetweenRefreshAndReplayStopsTheReplay() =
        assertReplayStopped { runBlocking { it.manager.selectServer(it.server.url("/other").toString()) } }

    @Test
    fun authorizedCallsFollowNoRedirect() {
        val h = harness().apply { seed(); on(ME_PATH, status(302, "Location" to "https://elsewhere.example.test/")) }
        assertEquals(302, h.call())
        assertEquals(1, h.requests.size)
    }
}
