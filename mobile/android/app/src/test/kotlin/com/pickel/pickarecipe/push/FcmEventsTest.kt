package com.pickel.pickarecipe.push

import android.app.Activity
import java.util.Collections
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.job
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FcmEventsTest {
    private val server = "https://recipes.test"
    private val relayOrigin = "https://push.test"
    private val nonce = "N".repeat(43)

    /**
     * Firebase's one intent thread: the fake FCM posts onNewToken on it when it creates a token,
     * and the fake relay posts the challenge on it after its 202, as the real ones do.
     */
    private val service = Executors.newSingleThreadExecutor()

    private class Api(private val service: java.util.concurrent.Executor, private val events: () -> FcmEvents, private val nonce: String) : PushServerApi, RelayApi {
        val calls: MutableList<String> = Collections.synchronizedList(mutableListOf())

        override suspend fun options(server: String) = ServerPush(unifiedPush = false, relayOrigins = listOf("https://push.test"))

        override suspend fun vapidKey(server: String) = "BVAPID"

        override suspend fun subscribe(server: String, endpoint: String, keys: PushKeys, lang: String) {
            calls += "subscribe $endpoint"
        }

        override suspend fun unsubscribe(server: String, endpoint: String) {
            calls += "unsubscribe $endpoint"
        }

        override suspend fun language(server: String, endpoint: String, lang: String) = Unit

        override suspend fun challenge(origin: String, token: String, vapidKey: String, appId: String): ChallengeAnswer {
            calls += "challenge $token"
            service.execute { events().challenge(mapOf("c" to nonce)) }
            return ChallengeAnswer.Sent
        }

        override suspend fun register(origin: String, token: String, vapidKey: String, appId: String, proof: String?): String {
            calls += "register $token ${proof != null}"
            return "$origin/push/sealed-$token"
        }
    }

    private class Store : PushStore {
        @Volatile var state = PushState()

        override suspend fun read() = state

        override suspend fun write(state: PushState) {
            this.state = state
        }
    }

    private class Distributors : com.pickel.pickarecipe.push.Distributors {
        override fun available() = false

        override suspend fun register(activity: Activity?, vapidKey: String) = error("no distributor")

        override fun unregister() = Unit
    }

    /** Creating the first token makes FCM call onNewToken on the service thread. */
    private class FirstToken(private val service: java.util.concurrent.Executor, private val events: () -> FcmEvents) : FcmTokens {
        override val configured = true

        @Volatile private var token: String? = null

        override suspend fun token(): String = token ?: "token1".also {
            token = it
            service.execute { events().newToken(it) }
        }

        override suspend fun renew() = error("not renewed")
    }

    @Test
    fun enableFinishesWhileItsOwnNewTokenWaitsForTheLock() = runBlocking {
        val scope = CoroutineScope(Dispatchers.IO + SupervisorJob())
        lateinit var events: FcmEvents
        val api = Api(service, { events }, nonce)
        val store = Store()
        val waiter = ChallengeWaiter(timeoutMillis = 10_000)
        val push = PushRegistrar(store, api, api, FirstToken(service) { events }, Distributors(), relayOrigin, "app", { PushOwner(server, "p", "a") }, waiter)
        events = FcmEvents(scope, waiter) { push.tokenChanged(it) }
        try {
            // Before the fix the nonce queued behind the blocked onNewToken, and this timed out as `network`.
            withTimeout(5_000) { push.enable("en", activity = null) }
            assertEquals("$relayOrigin/push/sealed-token1", store.state.record?.endpoint)
            // The deferred onNewToken then finds the same token registered and spends no challenge.
            service.submit {}.get(5, TimeUnit.SECONDS)
            withTimeout(5_000) { scope.coroutineContext.job.children.forEach { it.join() } }
            assertEquals(listOf("challenge token1", "register token1 true", "subscribe $relayOrigin/push/sealed-token1"), api.calls.toList())
        } finally {
            scope.coroutineContext.job.cancelAndJoin()
            service.shutdownNow()
        }
    }

    @Test
    fun newTokenReturnsAtOnceAndOnlyTheNewestIsRegistered() = runTest {
        val seen = mutableListOf<String>()
        val gate = CompletableDeferred<Unit>()
        val events = FcmEvents(this, ChallengeWaiter()) { token ->
            seen += token
            if (token == "a") gate.await()
        }
        events.newToken("a")
        runCurrent()
        events.newToken("b")
        events.newToken("c")
        runCurrent()
        assertEquals(listOf("a"), seen)
        gate.complete(Unit)
        testScheduler.advanceUntilIdle()
        assertEquals(listOf("a", "c"), seen)
    }

    @Test
    fun aFailedRegistrationIsLoggedNotThrown() = runTest {
        val events = FcmEvents(this, ChallengeWaiter()) { throw PushFailure(PushFailure.NETWORK) }
        events.newToken("a")
        testScheduler.advanceUntilIdle()
    }

    @Test
    fun onlyAChallengeWithoutANoticeGoesToTheWaiter() = runTest {
        val waiter = ChallengeWaiter()
        val events = FcmEvents(this, waiter) {}
        assertFalse(events.challenge(mapOf("p" to "body", "c" to nonce)))
        // Nothing waits: still a challenge, and dropped.
        assertTrue(events.challenge(mapOf("c" to nonce)))
        val armed = waiter.arm()
        assertTrue(events.challenge(mapOf("c" to "not a nonce!")))
        assertTrue(events.challenge(mapOf("c" to nonce)))
        assertEquals(nonce, armed.await())
    }
}
