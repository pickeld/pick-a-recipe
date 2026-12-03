package com.pickel.pickarecipe.push

import android.app.Activity
import java.security.GeneralSecurityException
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeout

/** FCM, when this build carries a Firebase project ([FirebaseSetup]). */
interface FcmTokens {
    val configured: Boolean

    /** The current registration token; throws [PushFailure] when FCM cannot give one. */
    suspend fun token(): String
}

/** A UnifiedPush distributor, such as ntfy. */
interface Distributors {
    /** True when one is installed that this app could use. */
    fun available(): Boolean

    /**
     * Picks the distributor (the system may ask the user, over [activity]), registers with the
     * server's [vapidKey], and returns the endpoint it answers with; throws [PushFailure].
     * The keys must be in the store first: the distributor reads them through [PushKeyManager].
     */
    suspend fun register(activity: Activity?, vapidKey: String): String

    fun unregister()
}

/** The signed-in server and WebView profile (the account), or nulls when nobody is. */
data class PushOwner(val server: String?, val profile: String?)

/**
 * P2-9: this device's one push subscription, for the session signed in now. A UnifiedPush
 * distributor wins when the server accepts its endpoints, so a device without Google services
 * still gets pushes; otherwise FCM through the relay this build pairs with ([relayOrigin]), if
 * the server lists it. Either way the server sends ordinary RFC 8291 Web Push.
 *
 * Every change runs one at a time. The server row goes first and the device's copy after,
 * so a failure never leaves the server pushing to keys this device dropped.
 */
class PushRegistrar(
    private val store: PushStore,
    private val api: PushServerApi,
    private val relay: RelayApi,
    private val fcm: FcmTokens,
    private val distributors: Distributors,
    private val relayOrigin: String,
    private val appId: String,
    private val owner: () -> PushOwner,
) {
    private val changes = Mutex()

    @Volatile private var cached: PushRecord? = null

    @Volatile private var loaded = false

    /** Whether this build and device have any way to receive a push. */
    fun supported(): Boolean = fcm.configured || distributors.available()

    suspend fun record(): PushRecord? {
        if (!loaded) {
            cached = store.read()
            loaded = true
        }
        return cached
    }

    /** True when the session signed in now has a working subscription on this device. */
    suspend fun enabled(): Boolean = record()?.takeIf { it.endpoint != null }?.belongs() == true

    /** Subscribes this device for the signed-in session, replacing any older subscription. */
    suspend fun enable(lang: String, activity: Activity?) = changes.withLock {
        val (server, profile) = owner()
        if (server == null) throw PushFailure(PushFailure.FAILED)
        val options = api.options(server)
        val vapidKey = api.vapidKey(server).ifEmpty { throw PushFailure(PushFailure.UNAVAILABLE) }
        val transports = buildList {
            if (options.unifiedPush && distributors.available()) add(PushTransport.UnifiedPush)
            if (fcm.configured && relayOrigin.isNotEmpty() && relayOrigin in options.relayOrigins) add(PushTransport.Fcm)
        }
        if (transports.isEmpty()) throw PushFailure(PushFailure.UNAVAILABLE)
        // Another account's or server's row can't be removed with this session: its keys just go.
        record()?.let { drop(it, remote = it.belongs()) }
        var failure = PushFailure(PushFailure.UNAVAILABLE)
        for (transport in transports) {
            val keys = PushKeys.generate()
            val draft = PushRecord.of(server, profile, transport, keys, lang)
            // UnifiedPush reads the keys from the store while it registers.
            save(draft)
            try {
                val endpoint = endpoint(transport, activity, vapidKey)
                api.subscribe(server, endpoint, keys, lang)
                save(draft.copy(endpoint = endpoint))
                return@withLock
            } catch (e: PushFailure) {
                drop(record(), remote = false)
                failure = e
                // Another transport may suit this server's policy better; any other refusal is final.
                if (e.code != PushFailure.NOT_ALLOWED) throw e
            }
        }
        throw failure
    }

    /** Unsubscribes on the server first; the device keeps its subscription if that fails. */
    suspend fun disable() = changes.withLock {
        val record = record() ?: return@withLock
        if (record.belongs()) record.endpoint?.let { api.unsubscribe(record.server, it) }
        drop(record, remote = false)
    }

    /** Before a sign-out or a server switch, while the session still works: best effort, then gone. */
    suspend fun leaving() = changes.withLock {
        val record = record() ?: return@withLock
        try {
            withTimeout(LEAVE_TIMEOUT_MILLIS) { drop(record, remote = record.belongs()) }
        } catch (e: TimeoutCancellationException) {
            drop(record, remote = false)
        } catch (e: PushFailure) {
            // Unreachable or refused: the row stays on the server, but the keys that open it go.
            drop(record, remote = false)
        }
    }

    /** `push.language`: the server sends this device's notifications in [lang]; best effort. */
    suspend fun language(lang: String) = changes.withLock {
        val record = record()?.takeIf { it.belongs() && it.lang != lang } ?: return@withLock
        val endpoint = record.endpoint ?: return@withLock
        runCatching { api.language(record.server, endpoint, lang) }.onSuccess { save(record.copy(lang = lang)) }
    }

    /** FCM handed out a new token: the relay seals a new endpoint, and the server swaps it in. */
    suspend fun tokenChanged(token: String) = changes.withLock {
        val record = record()?.takeIf { it.transport == PushTransport.Fcm && it.belongs() } ?: return@withLock
        val endpoint = relay.register(relayOrigin, token, api.vapidKey(record.server), appId)
        replaceEndpoint(record, endpoint)
    }

    /** The distributor moved this device to [endpoint], after the first registration. */
    suspend fun endpointChanged(endpoint: String) = changes.withLock {
        val record = record()?.takeIf { it.transport == PushTransport.UnifiedPush && it.belongs() } ?: return@withLock
        if (record.endpoint != null && record.endpoint != endpoint) replaceEndpoint(record, endpoint)
    }

    /** The distributor dropped this app, or was uninstalled: the server stops sending. */
    suspend fun unregistered() = changes.withLock {
        val record = record()?.takeIf { it.transport == PushTransport.UnifiedPush } ?: return@withLock
        runCatching { drop(record, remote = record.belongs()) }
        drop(record, remote = false)
    }

    /**
     * The plaintext of a push that came over [transport], or null: no subscription for the
     * session signed in now (another account's push is never shown), or keys that do not open it.
     */
    suspend fun open(transport: PushTransport, body: ByteArray): ByteArray? {
        val record = record()?.takeIf { it.transport == transport && it.belongs() } ?: return null
        return try {
            WebPushCrypto.decrypt(body, record.keys())
        } catch (e: GeneralSecurityException) {
            null
        } catch (e: IllegalArgumentException) {
            null
        }
    }

    /** For [PushKeyManager], which the UnifiedPush library calls synchronously. */
    fun current(): PushRecord? = cached

    private suspend fun endpoint(transport: PushTransport, activity: Activity?, vapidKey: String): String = when (transport) {
        PushTransport.UnifiedPush -> distributors.register(activity, vapidKey)
        PushTransport.Fcm -> relay.register(relayOrigin, fcm.token(), vapidKey, appId)
    }

    private suspend fun replaceEndpoint(record: PushRecord, endpoint: String) {
        api.subscribe(record.server, endpoint, record.keys(), record.lang)
        record.endpoint?.let { old -> runCatching { api.unsubscribe(record.server, old) } }
        save(record.copy(endpoint = endpoint))
    }

    /** Unsubscribes on the server when [remote] (throwing if that fails), then clears the device. */
    private suspend fun drop(record: PushRecord?, remote: Boolean) {
        if (record == null) return
        if (remote) record.endpoint?.let { api.unsubscribe(record.server, it) }
        if (record.transport == PushTransport.UnifiedPush) distributors.unregister()
        save(null)
    }

    private suspend fun save(record: PushRecord?) {
        store.write(record)
        cached = record
        loaded = true
    }

    private fun PushRecord.belongs(): Boolean = owner().let { belongsTo(it.server, it.profile) }

    private companion object {
        const val LEAVE_TIMEOUT_MILLIS = 5_000L
    }
}
