package com.pickel.pickarecipe.push

import android.app.Activity
import com.pickel.pickarecipe.diagnostics.AppLog
import java.security.GeneralSecurityException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

/** FCM, when this build carries a Firebase project ([FirebaseSetup]). */
interface FcmTokens {
    val configured: Boolean

    /** The current registration token; throws [PushFailure] when FCM cannot give one. */
    suspend fun token(): String

    /** Deletes the current token and returns a new one, after the relay found it dead. */
    suspend fun renew(): String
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

/** The signed-in server, WebView profile and server account id, or nulls when nobody is signed in. */
data class PushOwner(val server: String?, val profile: String?, val account: String? = null)

/**
 * P2-9: this device's one push subscription, for the session signed in now. A UnifiedPush
 * distributor wins when the server accepts its endpoints, so a device without Google services
 * still gets pushes; otherwise FCM through the relay this build pairs with ([relayOrigin]), if
 * the server lists it. Either way the server sends ordinary RFC 8291 Web Push.
 *
 * Every change runs one at a time. An endpoint is stored before the server hears of it, and
 * a server row this device gives up on stays in [PushState.pending] until a session of its
 * account deletes it: a lost answer, an offline sign-out or a failed delete never leaves the
 * server pushing to keys this device dropped without a record of it.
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
    challenges: ChallengeWaiter = ChallengeWaiter(),
) {
    private val changes = Mutex()

    private val proofs = TokenProofFlow(relay, fcm, challenges)

    /**
     * The FCM token this process last registered with the relay. FCM reports a token it just
     * created (or renewed after a 410) through onNewToken too; registering it again would
     * spend another challenge of the relay's 6 an hour for the same endpoint.
     */
    @Volatile private var relayToken: String? = null

    @Volatile private var cached: PushState? = null

    /** Whether this build and device have any way to receive a push. */
    fun supported(): Boolean = fcm.configured || distributors.available()

    suspend fun record(): PushRecord? = state().record

    /** True when the session signed in now has a working subscription on this device. */
    suspend fun enabled(): Boolean = record()?.takeIf { it.endpoint != null && it.confirmed }?.belongs() == true

    /** Subscribes this device for the signed-in session, replacing any older subscription. */
    suspend fun enable(lang: String, activity: Activity?) = changes.withLock {
        val owner = owner()
        val server = owner.server ?: throw PushFailure(PushFailure.FAILED)
        retryPending()
        val options = api.options(server)
        val vapidKey = api.vapidKey(server).ifEmpty { throw PushFailure(PushFailure.UNAVAILABLE) }
        val transports = buildList {
            if (options.unifiedPush && distributors.available()) add(PushTransport.UnifiedPush)
            if (fcm.configured && relayOrigin.isNotEmpty() && relayOrigin in options.relayOrigins) add(PushTransport.Fcm)
        }
        if (transports.isEmpty()) throw PushFailure(PushFailure.UNAVAILABLE)
        // Another account's or server's row can't be removed with this session: it waits in pending.
        record()?.let { old ->
            forget(old, owed = true)
            if (old.belongs()) retryPending()
        }
        var failure = PushFailure(PushFailure.UNAVAILABLE)
        for (transport in transports) {
            val keys = PushKeys.generate()
            // UnifiedPush reads the keys from the store while it registers.
            var draft = PushRecord.of(owner, server, transport, keys, lang)
            save(draft)
            try {
                draft = draft.copy(endpoint = endpoint(transport, activity, vapidKey))
                save(draft)
                subscribe(draft)
                return@withLock
            } catch (e: Throwable) {
                // Only a refusal the server explained proves it holds no row; anything else may have reached it.
                val refused = e is PushFailure && e.code != PushFailure.NETWORK && e.code != PushFailure.FAILED
                withContext(NonCancellable) { forget(draft, owed = !refused) }
                // Another transport may suit this server's policy better; any other refusal is final.
                if (e !is PushFailure || e.code != PushFailure.NOT_ALLOWED) throw e
                failure = e
            }
        }
        throw failure
    }

    /** Unsubscribes on the server first; the device keeps its subscription if that fails. */
    suspend fun disable() = changes.withLock {
        val record = record() ?: return@withLock
        if (record.belongs()) record.endpoint?.let { api.unsubscribe(record.server, it) }
        forget(record, owed = false)
    }

    /**
     * Before a sign-out or a server switch, while the session still works: the keys go at once,
     * and the server row is deleted now if it can be, or later by the next session of this account
     * (the server also drops it when it ends the sign-in).
     */
    suspend fun leaving() = changes.withLock {
        record()?.let { withContext(NonCancellable) { forget(it, owed = true) } }
        withTimeoutOrNull(LEAVE_TIMEOUT_MILLIS) { retryPending() }
    }

    /**
     * After a start or a sign-in: finishes what an earlier process could not. A subscription whose
     * server answer was lost is posted again (the server takes the same row twice), and deletes
     * this account still owes are retried. Best effort; throws only on a disk failure.
     */
    suspend fun resume() = changes.withLock {
        val record = record()
        if (record != null && !record.confirmed) {
            when {
                !record.belongs() || record.endpoint == null -> forget(record, owed = true)
                else -> try {
                    subscribe(record)
                } catch (e: PushFailure) {
                    if (e.code != PushFailure.NETWORK) forget(record, owed = e.code == PushFailure.FAILED)
                }
            }
        }
        retryPending()
    }

    /** `push.language`: the server sends this device's notifications in [lang]; best effort. */
    suspend fun language(lang: String) = changes.withLock {
        val record = record()?.takeIf { it.belongs() && it.lang != lang && it.confirmed } ?: return@withLock
        val endpoint = record.endpoint ?: return@withLock
        runCatching { api.language(record.server, endpoint, lang) }.onSuccess { save(record.copy(lang = lang)) }
    }

    /** FCM handed out a new token: the relay seals a new endpoint, and the server swaps it in. */
    suspend fun tokenChanged(token: String) = changes.withLock {
        val record = record()?.takeIf { it.transport == PushTransport.Fcm && it.belongs() } ?: return@withLock
        if (token == relayToken) return@withLock
        replaceEndpoint(record, relayEndpoint(token, api.vapidKey(record.server)))
    }

    /** The distributor moved this device to [endpoint], after the first registration. */
    suspend fun endpointChanged(endpoint: String) = changes.withLock {
        val record = record()?.takeIf { it.transport == PushTransport.UnifiedPush && it.belongs() } ?: return@withLock
        if (record.endpoint != null && record.endpoint != endpoint) replaceEndpoint(record, endpoint)
    }

    /** The distributor dropped this app, or was uninstalled: the server stops sending. */
    suspend fun unregistered() = changes.withLock {
        val record = record()?.takeIf { it.transport == PushTransport.UnifiedPush } ?: return@withLock
        forget(record, owed = true)
        if (record.belongs()) runCatching { retryPending() }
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
    fun current(): PushRecord? = cached?.record

    private suspend fun endpoint(transport: PushTransport, activity: Activity?, vapidKey: String): String = when (transport) {
        PushTransport.UnifiedPush -> distributors.register(activity, vapidKey)
        PushTransport.Fcm -> relayEndpoint(token = null, vapidKey)
    }

    /** [token], or the current one when null, registered with its ownership proof (PAR-059). */
    private suspend fun relayEndpoint(token: String?, vapidKey: String): String =
        proofs.register(relayOrigin, token, vapidKey, appId).also { relayToken = it.token }.endpoint

    /**
     * The same token or endpoint again: the row is posted again and nothing is deleted, since the
     * old endpoint is the live one. Otherwise the new endpoint is stored first, and the old row
     * is owed a delete until the server confirms it.
     */
    private suspend fun replaceEndpoint(record: PushRecord, endpoint: String) {
        val old = record.endpoint
        val moved = record.copy(endpoint = endpoint, confirmed = false)
        val owed = old?.takeIf { it != endpoint }?.let { PendingDelete(record.server, it, record.profile, record.account) }
        write(state().let { it.copy(record = moved, pending = owe(it.pending, owed)) })
        subscribe(moved)
        retryPending()
    }

    /** Posts [record]'s endpoint; once the server confirms it, the row is live and owes no delete. */
    private suspend fun subscribe(record: PushRecord) {
        val endpoint = record.endpoint ?: return
        api.subscribe(record.server, endpoint, record.keys(), record.lang)
        write(
            state().let { s ->
                s.copy(record = record.copy(confirmed = true), pending = s.pending.filterNot { it.server == record.server && it.endpoint == endpoint })
            },
        )
    }

    /** Clears the device's copy; when [owed], its server row joins [PushState.pending] in the same write. */
    private suspend fun forget(record: PushRecord, owed: Boolean) {
        if (record.transport == PushTransport.UnifiedPush) distributors.unregister()
        val entry = record.endpoint?.takeIf { owed }?.let { PendingDelete(record.server, it, record.profile, record.account) }
        write(state().let { it.copy(record = null, pending = owe(it.pending, entry)) })
    }

    /** Deletes the rows the session signed in now owes; one that fails stays for the next try. */
    private suspend fun retryPending() {
        val owner = owner()
        for (entry in state().pending.filter { it.ownedBy(owner) }) {
            // Never the live subscription's row: the same FCM token seals the same endpoint again.
            val live = state().record?.let { it.server == entry.server && it.endpoint == entry.endpoint } == true
            if (!live) {
                try {
                    api.unsubscribe(entry.server, entry.endpoint)
                } catch (e: PushFailure) {
                    if (e.code == PushFailure.NETWORK) return else continue
                }
            }
            write(state().let { it.copy(pending = it.pending - entry) })
        }
    }

    private suspend fun state(): PushState = cached ?: store.read().also { cached = it }

    private suspend fun save(record: PushRecord?) = write(state().copy(record = record))

    private suspend fun write(state: PushState) {
        store.write(state)
        cached = state
    }

    private fun PushRecord.belongs(): Boolean = owner().let { belongsTo(it.server, it.profile) }

    internal companion object {
        private const val TAG = "PushRegistrar"
        private const val LEAVE_TIMEOUT_MILLIS = 5_000L

        /**
         * A bound on the owed deletes, set far above any real count: one entry per endpoint this
         * device gave up on and could not delete yet, which takes many sign-ins to accounts that
         * never come back. The server also deletes an app row when its sign-in ends (sign-out,
         * revocation or expiry), so an entry dropped past this cap still goes, only later.
         */
        const val MAX_PENDING = 64

        /**
         * [pending] with [entry] owed: one entry per server and endpoint, the newest last. Past
         * [MAX_PENDING] the oldest go, with a warning that names no endpoint; [entry], the
         * endpoint that was live most recently, is never the one dropped.
         */
        fun owe(pending: List<PendingDelete>, entry: PendingDelete?): List<PendingDelete> {
            if (entry == null) return pending
            val kept = pending.filterNot { it.server == entry.server && it.endpoint == entry.endpoint } + entry
            if (kept.size <= MAX_PENDING) return kept
            AppLog.w(TAG, "dropped ${kept.size - MAX_PENDING} oldest owed push deletes past $MAX_PENDING")
            return kept.takeLast(MAX_PENDING)
        }
    }
}
