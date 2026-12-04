package com.pickel.pickarecipe.push

import android.app.Activity
import com.pickel.pickarecipe.diagnostics.AppLog
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class PushRegistrarTest {
    private val server = "https://recipes.test"
    private val relayOrigin = "https://push.test"
    private val upEndpoint = "https://ntfy.test/up123"

    private class MemoryStore : PushStore {
        var state = PushState()
        val record: PushRecord? get() = state.record
        val pending: List<String> get() = state.pending.map { it.endpoint }

        override suspend fun read() = state

        override suspend fun write(state: PushState) {
            this.state = state
        }
    }

    private class FakeApi(var options: ServerPush, var vapid: String = "BVAPID") : PushServerApi, RelayApi {
        val calls = mutableListOf<String>()
        val refuse = mutableMapOf<String, String>()

        private fun step(call: String) {
            calls += call
            refuse.entries.firstOrNull { call.startsWith(it.key) }?.let { throw PushFailure(it.value) }
        }

        override suspend fun options(server: String) = options.also { step("options") }

        override suspend fun vapidKey(server: String) = vapid.also { step("vapid") }

        override suspend fun subscribe(server: String, endpoint: String, keys: PushKeys, lang: String) = step("subscribe $endpoint $lang")

        override suspend fun unsubscribe(server: String, endpoint: String) = step("unsubscribe $endpoint")

        override suspend fun language(server: String, endpoint: String, lang: String) = step("language $endpoint $lang")

        /** An old relay: these tests cover the registrar; TokenProofTest covers the proof. */
        override suspend fun challenge(origin: String, token: String, vapidKey: String, appId: String) = ChallengeAnswer.NotSupported

        override suspend fun register(origin: String, token: String, vapidKey: String, appId: String, proof: String?): String {
            step("register $token $vapidKey $appId")
            return "$origin/push/sealed-$token"
        }
    }

    private class FakeDistributors(var installed: Boolean, private val endpoint: String) : Distributors {
        var registered = 0
        var unregistered = 0

        override fun available() = installed

        override suspend fun register(activity: Activity?, vapidKey: String): String {
            registered++
            return endpoint
        }

        override fun unregister() {
            unregistered++
        }
    }

    private class FakeFcm(override val configured: Boolean) : FcmTokens {
        var next = "token1"

        override suspend fun token() = next

        override suspend fun renew() = "renewed".also { next = it }
    }

    private val store = MemoryStore()
    private var owner = PushOwner(server, "profile-a", "acct-a")

    private fun registrar(
        api: FakeApi,
        distributors: FakeDistributors = FakeDistributors(installed = false, endpoint = upEndpoint),
        fcm: FakeFcm = FakeFcm(configured = true),
    ) = PushRegistrar(store, api, api, fcm, distributors, relayOrigin, "com.pickel.pickarecipe", { owner })

    private suspend fun assertFails(code: String, block: suspend () -> Unit) {
        try {
            block()
            fail("expected $code")
        } catch (e: PushFailure) {
            assertEquals(code, e.code)
        }
    }

    @Test
    fun prefersUnifiedPushWhenTheServerAcceptsIt() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = true, relayOrigins = listOf(relayOrigin)))
        val distributors = FakeDistributors(installed = true, endpoint = upEndpoint)
        val push = registrar(api, distributors)
        push.enable("he", activity = null)
        assertEquals(listOf("options", "vapid", "subscribe $upEndpoint he"), api.calls)
        assertEquals(PushTransport.UnifiedPush, store.record?.transport)
        assertEquals(upEndpoint, store.record?.endpoint)
        assertEquals("profile-a", store.record?.profile)
        assertTrue(push.enabled())
    }

    @Test
    fun usesFcmThroughTheRelayTheServerLists() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        registrar(api).enable("en", activity = null)
        val endpoint = "$relayOrigin/push/sealed-token1"
        assertEquals(listOf("options", "vapid", "register token1 BVAPID com.pickel.pickarecipe", "subscribe $endpoint en"), api.calls)
        assertEquals(PushTransport.Fcm, store.record?.transport)
        assertEquals(endpoint, store.record?.endpoint)
    }

    @Test
    fun fallsBackToFcmWhenTheServerRefusesTheDistributor() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = true, relayOrigins = listOf(relayOrigin)))
        api.refuse["subscribe $upEndpoint"] = PushFailure.NOT_ALLOWED
        val distributors = FakeDistributors(installed = true, endpoint = upEndpoint)
        registrar(api, distributors).enable("en", activity = null)
        assertEquals(1, distributors.unregistered)
        assertEquals(PushTransport.Fcm, store.record?.transport)
    }

    @Test
    fun anyOtherRefusalIsFinalAndLeavesNothing() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = true, relayOrigins = listOf(relayOrigin)))
        api.refuse["subscribe"] = "push_endpoint_taken"
        val push = registrar(api, FakeDistributors(installed = true, endpoint = upEndpoint))
        assertFails("push_endpoint_taken") { push.enable("en", activity = null) }
        assertNull(store.record)
        assertFalse(push.enabled())
    }

    @Test
    fun unavailableWithoutATransportThisServerTakes() = runTest {
        // Another relay than this build's, no distributor, and no Firebase project.
        assertFails(PushFailure.UNAVAILABLE) {
            registrar(FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf("https://other.test")))).enable("en", null)
        }
        assertFails(PushFailure.UNAVAILABLE) {
            registrar(FakeApi(ServerPush(unifiedPush = true, relayOrigins = listOf(relayOrigin))), fcm = FakeFcm(configured = false))
                .enable("en", null)
        }
        assertFails(PushFailure.UNAVAILABLE) {
            registrar(FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)), vapid = "")).enable("en", null)
        }
        assertNull(store.record)
    }

    @Test
    fun enablingAgainReplacesTheOldSubscription() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val fcm = FakeFcm(configured = true)
        val push = registrar(api, fcm = fcm)
        push.enable("en", null)
        fcm.next = "token2"
        push.enable("en", null)
        assertTrue("unsubscribe $relayOrigin/push/sealed-token1" in api.calls)
        assertEquals("$relayOrigin/push/sealed-token2", store.record?.endpoint)
    }

    @Test
    fun aSubscriptionLeftFromAnotherServerIsDroppedWithoutAskingIt() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val push = registrar(api)
        owner = PushOwner("https://old.test", "profile-a", "acct-a")
        push.enable("en", null)
        owner = PushOwner(server, "profile-a", "acct-a")
        api.refuse["unsubscribe"] = PushFailure.NETWORK // it would fail: no bearer for that server
        push.enable("en", null)
        assertEquals(server, store.record?.server)
    }

    @Test
    fun disableAsksTheServerFirstAndKeepsTheSubscriptionIfItFails() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val push = registrar(api)
        push.enable("en", null)
        api.refuse["unsubscribe"] = PushFailure.NETWORK
        assertFails(PushFailure.NETWORK) { push.disable() }
        assertTrue(push.enabled())
        api.refuse.clear()
        push.disable()
        assertNull(store.record)
    }

    @Test
    fun leavingDropsTheSubscriptionEvenWhenTheServerIsUnreachable() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = true, relayOrigins = emptyList()))
        val distributors = FakeDistributors(installed = true, endpoint = upEndpoint)
        val push = registrar(api, distributors)
        push.enable("en", null)
        api.refuse["unsubscribe"] = PushFailure.NETWORK
        push.leaving()
        assertNull(store.record)
        assertEquals(1, distributors.unregistered)
    }

    @Test
    fun opensOnlyForTheSessionThatSubscribed() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val push = registrar(api)
        push.enable("en", null)
        val keys = store.record!!.keys()
        val body = sealFor(keys, """{"title":"Recipe saved"}""")
        assertEquals("""{"title":"Recipe saved"}""", push.open(PushTransport.Fcm, body)?.decodeToString())
        assertNull(push.open(PushTransport.UnifiedPush, body))
        owner = PushOwner(server, "profile-b", "acct-b") // another account signed in after an expiry
        assertNull(push.open(PushTransport.Fcm, body))
        assertFalse(push.enabled())
        owner = PushOwner(null, null)
        assertNull(push.open(PushTransport.Fcm, body))
    }

    @Test
    fun aNewTokenMovesTheSubscription() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val push = registrar(api)
        push.enable("en", null)
        api.calls.clear()
        push.tokenChanged("token9")
        val endpoint = "$relayOrigin/push/sealed-token9"
        assertEquals(
            listOf("vapid", "register token9 BVAPID com.pickel.pickarecipe", "subscribe $endpoint en", "unsubscribe $relayOrigin/push/sealed-token1"),
            api.calls,
        )
        assertEquals(endpoint, store.record?.endpoint)
    }

    @Test
    fun languageMovesOnlyThisDevicesRow() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val push = registrar(api)
        push.language("he") // nothing subscribed
        push.enable("en", null)
        api.calls.clear()
        push.language("he")
        push.language("he")
        assertEquals(listOf("language $relayOrigin/push/sealed-token1 he"), api.calls)
        assertEquals("he", store.record?.lang)
    }

    @Test
    fun aDistributorThatDropsTheAppEndsTheSubscription() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = true, relayOrigins = emptyList()))
        val push = registrar(api, FakeDistributors(installed = true, endpoint = upEndpoint))
        push.enable("en", null)
        push.endpointChanged("https://ntfy.test/moved")
        assertEquals("https://ntfy.test/moved", store.record?.endpoint)
        push.unregistered()
        assertNull(store.record)
        assertTrue("unsubscribe https://ntfy.test/moved" in api.calls)
    }

    @Test
    fun theTokenThisProcessJustRegisteredIsNotRegisteredAgain() = runTest {
        // FCM reports a token it just created through onNewToken too: another challenge would be wasted.
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val push = registrar(api)
        push.enable("en", null)
        api.calls.clear()
        push.tokenChanged("token1")
        assertEquals(emptyList<String>(), api.calls)
        assertTrue(push.enabled())
    }

    @Test
    fun theSameTokenAgainNeverDeletesTheLiveRow() = runTest {
        // The relay seals the same endpoint for the same token: deleting the "old" one would end the subscription.
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        registrar(api).enable("en", null)
        api.calls.clear()
        // A later process, which does not know the token was registered already.
        val push = registrar(api)
        push.tokenChanged("token1")
        val endpoint = "$relayOrigin/push/sealed-token1"
        assertEquals(listOf("vapid", "register token1 BVAPID com.pickel.pickarecipe", "subscribe $endpoint en"), api.calls)
        assertEquals(endpoint, store.record?.endpoint)
        assertTrue(push.enabled())
        assertEquals(emptyList<String>(), store.pending)
    }

    @Test
    fun aFailedDeleteOfTheOldEndpointIsOwedAndPaidLater() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val push = registrar(api)
        push.enable("en", null)
        api.refuse["unsubscribe"] = PushFailure.NETWORK
        push.tokenChanged("token9")
        assertEquals("$relayOrigin/push/sealed-token9", store.record?.endpoint)
        assertEquals(listOf("$relayOrigin/push/sealed-token1"), store.pending)
        api.refuse.clear()
        api.calls.clear()
        push.resume()
        assertEquals(listOf("unsubscribe $relayOrigin/push/sealed-token1"), api.calls)
        assertEquals(emptyList<String>(), store.pending)
        // A later sign-out deletes the row that is live now.
        push.leaving()
        assertTrue("unsubscribe $relayOrigin/push/sealed-token9" in api.calls)
    }

    @Test
    fun anOfflineSignOutOwesTheDeleteToTheNextSessionOfTheAccount() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val push = registrar(api)
        push.enable("en", null)
        val endpoint = "$relayOrigin/push/sealed-token1"
        api.refuse["unsubscribe"] = PushFailure.NETWORK
        push.leaving()
        assertNull(store.record)
        assertEquals(listOf(endpoint), store.pending)
        api.refuse.clear()
        api.calls.clear()
        // Another account can't delete it: the server scopes the delete to its owner.
        owner = PushOwner(server, "profile-b", "acct-b")
        push.resume()
        assertEquals(emptyList<String>(), api.calls)
        assertEquals(listOf(endpoint), store.pending)
        // The same account back, under a new profile after its sign-out.
        owner = PushOwner(server, "profile-c", "acct-a")
        push.resume()
        assertEquals(listOf("unsubscribe $endpoint"), api.calls)
        assertEquals(emptyList<String>(), store.pending)
    }

    @Test
    fun aLostSubscribeAnswerIsOwedADelete() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        api.refuse["subscribe"] = PushFailure.NETWORK
        val push = registrar(api)
        assertFails(PushFailure.NETWORK) { push.enable("en", null) }
        assertNull(store.record)
        assertEquals(listOf("$relayOrigin/push/sealed-token1"), store.pending)
        api.refuse.clear()
        push.resume()
        assertTrue("unsubscribe $relayOrigin/push/sealed-token1" in api.calls)
        assertEquals(emptyList<String>(), store.pending)
    }

    @Test
    fun anEndpointIsStoredBeforeTheServerHearsOfItAndPostedAgainAfterARestart() = runTest {
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val endpoint = "$relayOrigin/push/sealed-token1"
        val seen = mutableListOf<PushRecord?>()
        val spying = object : PushServerApi by api {
            override suspend fun subscribe(server: String, endpoint: String, keys: PushKeys, lang: String) {
                seen += store.record
                api.subscribe(server, endpoint, keys, lang)
            }
        }
        PushRegistrar(store, spying, api, FakeFcm(configured = true), FakeDistributors(false, upEndpoint), relayOrigin, "app", { owner })
            .enable("en", null)
        assertEquals(endpoint, seen.single()?.endpoint)
        assertFalse(seen.single()!!.confirmed)
        // A process that died before the answer: the next one posts it again.
        store.state = store.state.copy(record = store.record!!.copy(confirmed = false))
        val restarted = registrar(api)
        assertFalse(restarted.enabled())
        api.calls.clear()
        restarted.resume()
        assertEquals(listOf("subscribe $endpoint en"), api.calls)
        assertTrue(restarted.enabled())
    }

    @Test
    fun owedDeletesAreKeptOncePerEndpointWithTheNewestOwner() {
        val old = PendingDelete(server, "https://p/1", "profile-a", "acct-a")
        val other = PendingDelete(server, "https://p/2", "profile-a", "acct-a")
        val again = PendingDelete(server, "https://p/1", "profile-b", "acct-b")
        assertEquals(listOf(other, again), PushRegistrar.owe(listOf(old, other), again))
        // The same endpoint on another server is another row.
        val elsewhere = old.copy(server = "https://other.test")
        assertEquals(listOf(old, elsewhere), PushRegistrar.owe(listOf(old), elsewhere))
        assertEquals(listOf(old), PushRegistrar.owe(listOf(old), null))
    }

    @Test
    fun pastTheCapTheOldestGoWithAWarningAndTheNewestStays() {
        // Review of P2-9: the cap used to drop the oldest silently, at 8.
        val full = (1..PushRegistrar.MAX_PENDING).map { PendingDelete(server, "https://p/secret-$it", "profile-x", "acct-x") }
        val newest = PendingDelete(server, "https://p/secret-new", "profile-a", "acct-a")
        val kept = PushRegistrar.owe(full, newest)
        assertEquals(PushRegistrar.MAX_PENDING, kept.size)
        assertEquals(newest, kept.last())
        assertFalse(full.first() in kept)
        val warning = AppLog.recent().last()
        assertTrue(warning, "dropped 1 oldest owed push deletes" in warning)
        assertFalse(warning, "secret" in warning)
    }

    @Test
    fun anOfflineSignOutWithAFullListStillOwesTheLiveRow() = runTest {
        // Owed by an account that never came back, so this session can't pay them.
        val stale = (1..PushRegistrar.MAX_PENDING).map { PendingDelete(server, "https://p/$it", "profile-x", "acct-x") }
        store.state = PushState(pending = stale)
        val api = FakeApi(ServerPush(unifiedPush = false, relayOrigins = listOf(relayOrigin)))
        val push = registrar(api)
        push.enable("en", null)
        api.refuse["unsubscribe"] = PushFailure.NETWORK
        push.leaving()
        assertEquals(PushRegistrar.MAX_PENDING, store.pending.size)
        assertEquals("$relayOrigin/push/sealed-token1", store.pending.last())
    }

    /** RFC 8291 encryption to [keys], via [TestSender]. */
    private fun sealFor(keys: PushKeys, text: String): ByteArray = TestSender.seal(text.encodeToByteArray(), keys)
}
