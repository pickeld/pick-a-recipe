package com.pickel.pickarecipe.push

import android.app.Activity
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
        var record: PushRecord? = null
        var writes = 0

        override suspend fun read() = record

        override suspend fun write(record: PushRecord?) {
            writes++
            this.record = record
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

        override suspend fun register(origin: String, token: String, vapidKey: String, appId: String): String {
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
    }

    private val store = MemoryStore()
    private var owner = PushOwner(server, "profile-a")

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
        owner = PushOwner("https://old.test", "profile-a")
        push.enable("en", null)
        owner = PushOwner(server, "profile-a")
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
        owner = PushOwner(server, "profile-b") // another account signed in after an expiry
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

    /** RFC 8291 encryption to [keys], via [TestSender]. */
    private fun sealFor(keys: PushKeys, text: String): ByteArray = TestSender.seal(text.encodeToByteArray(), keys)
}
