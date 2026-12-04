package com.pickel.pickarecipe.push

import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runTest
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.OkHttpClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class TokenProofTest {
    private val origin = "https://push.test"
    private val nonce = "A".repeat(50)

    /** A scripted relay. A 202 with a nonce delivers it before the answer returns, as FCM may. */
    private class FakeRelay(private val waiter: ChallengeWaiter) : RelayApi {
        val challenges = ArrayDeque<Pair<ChallengeAnswer, String?>>()
        val registers = ArrayDeque<String?>()
        val calls = mutableListOf<String>()

        fun challenge(answer: ChallengeAnswer, deliver: String? = null) = apply { challenges += answer to deliver }

        fun register(refusal: String? = null) = apply { registers += refusal }

        override suspend fun challenge(origin: String, token: String, vapidKey: String, appId: String): ChallengeAnswer {
            calls += "challenge $token $vapidKey $appId"
            val (answer, deliver) = challenges.removeFirst()
            deliver?.let { waiter.offer(it) }
            return answer
        }

        override suspend fun register(origin: String, token: String, vapidKey: String, appId: String, proof: String?): String {
            calls += "register $token $vapidKey $appId ${proof ?: "-"}"
            registers.removeFirst()?.let { throw PushFailure(it) }
            return "$origin/push/sealed-$token"
        }
    }

    private class FakeFcm : FcmTokens {
        var current = "token1"
        var renewals = 0

        override val configured = true

        override suspend fun token() = current

        override suspend fun renew(): String {
            renewals++
            current = "token${renewals + 1}"
            return current
        }
    }

    private val waiter = ChallengeWaiter()
    private val relay = FakeRelay(waiter)
    private val fcm = FakeFcm()
    private val pauses = mutableListOf<Long>()

    private suspend fun register(token: String? = null) =
        TokenProofFlow(relay, fcm, waiter, pause = { pauses += it }).register(origin, token, "BVAPID", "app")

    private suspend fun assertFails(code: String) {
        try {
            register()
            fail("expected $code")
        } catch (e: PushFailure) {
            assertEquals(code, e.code)
        }
    }

    @Test
    fun provesOwnershipWithTheSameFourFields() = runTest {
        relay.challenge(ChallengeAnswer.Sent, deliver = nonce).register()
        assertEquals(RelayEndpoint("$origin/push/sealed-token1", "token1"), register())
        assertEquals(listOf("challenge token1 BVAPID app", "register token1 BVAPID app $nonce"), relay.calls)
    }

    @Test
    fun aNonceThatArrivesAfterTheAnswerStillLands() = runTest {
        relay.challenge(ChallengeAnswer.Sent).register()
        val proof = TokenProofFlow(relay, fcm, waiter, pause = {})
        val result = async { proof.register(origin, "token7", "BVAPID", "app") }
        testScheduler.advanceTimeBy(5_000)
        assertTrue(waiter.offer(nonce))
        assertEquals("token7", result.await().token)
        assertEquals("register token7 BVAPID app $nonce", relay.calls.last())
    }

    @Test
    fun anOldRelayGetsTheRegistrationWithoutAProof() = runTest {
        relay.challenge(ChallengeAnswer.NotSupported).register()
        register()
        assertEquals("register token1 BVAPID app -", relay.calls.last())
        // The waiter was disarmed: a late nonce is dropped.
        assertFalse(waiter.offer(nonce))
    }

    @Test
    fun proofRequiredAfterTheOldRelayPathIsFailed() = runTest {
        relay.challenge(ChallengeAnswer.NotSupported).register(ProofAttempt.PROOF_REQUIRED)
        assertFails(PushFailure.FAILED)
    }

    @Test
    fun aDeadTokenIsRenewedOnce() = runTest {
        relay.challenge(ChallengeAnswer.TokenUnregistered).challenge(ChallengeAnswer.Sent, nonce).register()
        assertEquals("token2", register().token)
        assertEquals(1, fcm.renewals)
        assertEquals("challenge token2 BVAPID app", relay.calls[1])
    }

    @Test
    fun aRenewedTokenThatIsDeadToo() = runTest {
        relay.challenge(ChallengeAnswer.TokenUnregistered).challenge(ChallengeAnswer.TokenUnregistered)
        assertFails(PushFailure.FAILED)
        assertEquals(1, fcm.renewals)
    }

    @Test
    fun aShortRateLimitIsWaitedOutOnce() = runTest {
        relay.challenge(ChallengeAnswer.RateLimited(7)).challenge(ChallengeAnswer.Sent, nonce).register()
        register()
        assertEquals(listOf(7_000L), pauses)
    }

    @Test
    fun aLongOrRepeatedRateLimitFailsAsNetwork() = runTest {
        relay.challenge(ChallengeAnswer.RateLimited(600))
        assertFails(PushFailure.NETWORK)
        assertEquals(emptyList<Long>(), pauses)
        relay.challenge(ChallengeAnswer.RateLimited(2)).challenge(ChallengeAnswer.RateLimited(2))
        assertFails(PushFailure.NETWORK)
        assertEquals(listOf(2_000L), pauses)
    }

    @Test
    fun aBadRequestIsNeverRetried() = runTest {
        relay.challenge(ChallengeAnswer.Refused)
        assertFails(PushFailure.FAILED)
        assertEquals(1, relay.calls.size)
    }

    @Test
    fun anUnavailableProviderFailsAsNetwork() = runTest {
        relay.challenge(ChallengeAnswer.Unavailable)
        assertFails(PushFailure.NETWORK)
        assertEquals(1, relay.calls.size)
    }

    @Test
    fun noChallengeWithinSixtySecondsIsANetworkFailure() = runTest {
        relay.challenge(ChallengeAnswer.Sent)
        assertFails(PushFailure.NETWORK)
        assertEquals(ChallengeWaiter.TIMEOUT_MILLIS, currentTime)
        assertEquals(1, relay.calls.size)
        assertFalse(waiter.offer(nonce))
    }

    @Test
    fun theWholeFlowEndsWithinItsDeadline() = runTest {
        // A 20 s pause, a nonce 50 s late, a refused proof, then no nonce: 130 s without the deadline.
        relay.challenge(ChallengeAnswer.RateLimited(20)).challenge(ChallengeAnswer.Sent).register(ProofAttempt.INVALID_PROOF)
            .challenge(ChallengeAnswer.Sent)
        val late = launch {
            delay(70_000)
            assertTrue(waiter.offer(nonce))
        }
        try {
            TokenProofFlow(relay, fcm, waiter).register(origin, null, "BVAPID", "app")
            fail("expected network")
        } catch (e: PushFailure) {
            assertEquals(PushFailure.NETWORK, e.code)
        }
        late.join()
        assertEquals(TokenProofFlow.DEADLINE_MILLIS, currentTime)
        assertEquals(4, relay.calls.size)
        assertFalse(waiter.offer(nonce))
    }

    @Test
    fun theDeadlineLeavesTheBridgeTimeForTheServerCalls() {
        // push.enable's 2 minutes also cover the handshake and VAPID key calls before the proof.
        assertTrue(TokenProofFlow.DEADLINE_MILLIS <= 90_000)
        assertTrue(TokenProofFlow.DEADLINE_MILLIS > ChallengeWaiter.TIMEOUT_MILLIS + ProofAttempt.MAX_PAUSE_SECONDS * 1000)
    }

    @Test
    fun aRefusedProofAsksForOneNewChallenge() = runTest {
        relay.challenge(ChallengeAnswer.Sent, nonce).register(ProofAttempt.INVALID_PROOF)
            .challenge(ChallengeAnswer.Sent, "B".repeat(50)).register()
        register()
        assertEquals("register token1 BVAPID app ${"B".repeat(50)}", relay.calls.last())
    }

    @Test
    fun aSecondRefusedProofIsFailed() = runTest {
        relay.challenge(ChallengeAnswer.Sent, nonce).register(ProofAttempt.PROOF_EXPIRED)
            .challenge(ChallengeAnswer.Sent, nonce).register(ProofAttempt.INVALID_PROOF)
        assertFails(PushFailure.FAILED)
        assertEquals(4, relay.calls.size)
    }

    @Test
    fun anyOtherRegisterRefusalIsKeptAsBefore() = runTest {
        relay.challenge(ChallengeAnswer.Sent, nonce).register("platform_unavailable")
        assertFails("platform_unavailable")
    }

    @Test
    fun neverMoreThanThreeChallenges() = runTest {
        relay.challenge(ChallengeAnswer.RateLimited(1)).challenge(ChallengeAnswer.TokenUnregistered)
            .challenge(ChallengeAnswer.Sent, nonce).register(ProofAttempt.INVALID_PROOF)
        assertFails(PushFailure.NETWORK)
        assertEquals(3, relay.calls.count { it.startsWith("challenge") })
    }

    @Test
    fun theWaiterTakesOnlyANonceAndOnlyWhenArmed() = runTest {
        assertFalse(waiter.offer(nonce))
        val armed = waiter.arm()
        assertFalse(waiter.offer("A".repeat(129)))
        assertFalse(waiter.offer(""))
        assertFalse(waiter.offer("abc=="))
        assertFalse(waiter.offer("a.b"))
        assertTrue(waiter.offer("aZ09_-".repeat(21) + "xy"))
        assertFalse(waiter.offer(nonce))
        assertEquals("aZ09_-".repeat(21) + "xy", armed.await())
        val closed = waiter.arm()
        closed.close()
        assertFalse(waiter.offer(nonce))
    }

    @Test
    fun answersMapByStatus() {
        assertEquals(ChallengeAnswer.Sent, ChallengeAnswer.of(202, null))
        assertEquals(ChallengeAnswer.NotSupported, ChallengeAnswer.of(404, null))
        assertEquals(ChallengeAnswer.TokenUnregistered, ChallengeAnswer.of(410, null))
        assertEquals(ChallengeAnswer.RateLimited(12), ChallengeAnswer.of(429, " 12 "))
        assertEquals(ChallengeAnswer.RateLimited(60), ChallengeAnswer.of(429, "Wed, 21 Oct 2026 07:28:00 GMT"))
        assertEquals(ChallengeAnswer.RateLimited(60), ChallengeAnswer.of(429, null))
        assertEquals(ChallengeAnswer.Unavailable, ChallengeAnswer.of(502, null))
        assertEquals(ChallengeAnswer.Unavailable, ChallengeAnswer.of(503, null))
        assertEquals(ChallengeAnswer.Refused, ChallengeAnswer.of(400, null))
        assertEquals(ChallengeAnswer.Refused, ChallengeAnswer.of(413, null))
        assertEquals(ChallengeAnswer.Refused, ChallengeAnswer.of(200, null))
    }

    @Test
    fun httpSendsExactlyTheRegistrationWithoutCredentials() {
        MockWebServer().use { server ->
            server.start()
            val relayOrigin = server.url("").toString().trimEnd('/')
            val api = HttpPushApi({ fail("the relay never gets the authorized client"); OkHttpClient() }, OkHttpClient(), "ua")
            server.enqueue(MockResponse.Builder().code(429).addHeader("Retry-After", "30").body("""{"error":"rate_limited"}""").build())
            server.enqueue(MockResponse.Builder().code(202).body("""{"expires_in":300}""").build())
            server.enqueue(MockResponse.Builder().code(201).body("""{"endpoint":"$relayOrigin/push/abc"}""").build())
            server.enqueue(MockResponse.Builder().code(403).body("""{"error":"invalid_proof"}""").build())
            runBlocking {
                assertEquals(ChallengeAnswer.RateLimited(30), api.challenge(relayOrigin, "tok", "BVAPID", "app"))
                assertEquals(ChallengeAnswer.Sent, api.challenge(relayOrigin, "tok", "BVAPID", "app"))
                assertEquals("$relayOrigin/push/abc", api.register(relayOrigin, "tok", "BVAPID", "app", nonce))
                try {
                    api.register(relayOrigin, "tok", "BVAPID", "app", nonce)
                    fail("expected invalid_proof")
                } catch (e: PushFailure) {
                    assertEquals(ProofAttempt.INVALID_PROOF, e.code)
                }
            }
            val fields = """"platform":"fcm","token":"tok","vapid_key":"BVAPID","app_id":"app""""
            val challenge = server.takeRequest()
            assertEquals("/register/challenge", challenge.url.encodedPath)
            assertNull(challenge.headers["Authorization"])
            assertEquals("{$fields}", challenge.body?.utf8())
            server.takeRequest()
            val register = server.takeRequest()
            assertEquals("/register", register.url.encodedPath)
            assertEquals("{$fields,\"proof\":\"$nonce\"}", register.body?.utf8())
        }
    }
}
