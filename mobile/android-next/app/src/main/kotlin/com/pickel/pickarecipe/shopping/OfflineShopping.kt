package com.pickel.pickarecipe.shopping

import android.util.Log
import com.pickel.pickarecipe.auth.SignedOut
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull

/** How a [OfflineShopping.sync] ended. */
enum class SyncOutcome { Saved, Failed, Fenced }

/**
 * P2-12: keeps the last shopping list of the signed-in account for a cold
 * start without network. Fetched with the app's Bearer session after every
 * sign-in or restore, and when the app comes to the foreground online, at
 * most once per [REFRESH_MILLIS]. A user sign-out wipes it; an expiry hides
 * it until a fetch shows the same account is back. Check-offs made on the
 * offline screen are queued with it and sent before the next fetch.
 */
class OfflineShopping(
    private val store: OfflineShoppingStore,
    private val remote: ShoppingRemote,
    private val scope: CoroutineScope,
    /** The selected server, when it has a session. */
    private val signedInServer: () -> String?,
    private val online: () -> Boolean,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val syncing = Mutex()

    @Volatile
    private var lastAttempt: Long? = null

    /** The copy to show offline for [server], or null. */
    suspend fun offlineList(server: String): StoredShopping? = store.forServer(server)

    /** Startup handed off for [server]: a session was just restored or signed in. */
    fun refresh(server: String) {
        lastAttempt = clock()
        scope.launch { sync(server) }
    }

    /**
     * Startup is about to load the WebView for [server]. With check-offs
     * queued offline, they go first, so the web shows them; the wait is
     * bounded by [FLUSH_WAIT_MILLIS], after which they stay queued for the
     * next try. Without any, the list is refreshed in the background.
     */
    suspend fun ready(server: String) {
        val queued = try {
            store.read()?.takeIf { it.server == server }?.toggles.orEmpty()
        } catch (e: IOException) {
            emptyList()
        }
        if (queued.isEmpty()) return refresh(server)
        lastAttempt = clock()
        withTimeoutOrNull(FLUSH_WAIT_MILLIS) { sync(server) }
    }

    /**
     * A check-off on the offline screen, queued until the next sync; null if
     * the copy changed meanwhile or couldn't be written. Last write wins per item.
     */
    suspend fun toggle(server: String, id: Long, checked: Boolean): StoredShopping? {
        val toggle = QueuedToggle(id, checked, Instant.ofEpochMilli(clock()).toString())
        var updated: StoredShopping? = null
        guarded("check-off") {
            store.edit { stored ->
                stored?.takeIf { it.server == server && it.verified }
                    ?.let { it.copy(toggles = it.toggles.with(toggle)) }
                    .also { updated = it } ?: stored
            }
        }
        return updated
    }

    /** An activity started. */
    fun foregrounded() {
        val server = signedInServer() ?: return
        val last = lastAttempt
        if (last != null && clock() - last < REFRESH_MILLIS) return
        if (!online()) return
        refresh(server)
    }

    fun signedOut(reason: SignedOut.Reason) {
        scope.launch {
            guarded("sign-out") { if (reason == SignedOut.Reason.User) store.wipe() else store.markUnverified() }
        }
    }

    /**
     * Checks whose session this is, drops a copy that belongs to another
     * server or account, then fetches and saves the list. Nothing is saved
     * when a sign-out or expiry came in meanwhile.
     */
    suspend fun sync(server: String): SyncOutcome = syncing.withLock {
        val since = store.epoch
        val account = when (val me = remote.account(server)) {
            is Remote.Ok -> me.value
            else -> return@withLock SyncOutcome.Failed
        }
        if (!guarded("account check") { store.edit(since) { it?.takeIf { stored -> sameAccount(stored, server, account) } } }) {
            return@withLock SyncOutcome.Fenced
        }
        if (!flush(server, since)) return@withLock SyncOutcome.Fenced
        val list = when (val fetched = remote.list(server)) {
            is Remote.Ok -> fetched.value
            else -> return@withLock SyncOutcome.Failed
        }
        val saved = guarded("save") {
            store.edit(since) { StoredShopping(server, account, verified = true, clock(), list, it?.toggles.orEmpty()) }
        }
        if (saved) SyncOutcome.Saved else SyncOutcome.Fenced
    }

    /**
     * Sends the queued check-offs, oldest first, through the web's own PATCH.
     * One the server took, or refused for good (a 4xx other than [KEPT_STATUSES]),
     * leaves the queue; a 5xx or no answer keeps it for the next try, and no
     * answer at all stops this round. A newer tap on the same item meanwhile
     * stays queued. False when fenced or the queue couldn't be written.
     */
    private suspend fun flush(server: String, since: Long): Boolean {
        val queued = store.read()?.toggles.orEmpty()
        val done = mutableListOf<QueuedToggle>()
        for (toggle in queued) {
            when (val sent = remote.setChecked(server, toggle)) {
                is Remote.Ok -> done += toggle
                is Remote.Rejected -> if (sent.status in 400..499 && sent.status !in KEPT_STATUSES) {
                    Log.w(TAG, "Dropped a queued check-off of item ${toggle.id}: HTTP ${sent.status}")
                    done += toggle
                }
                Remote.Failed -> break
            }
        }
        if (done.isEmpty()) return true
        return guarded("flush") { store.edit(since) { it?.copy(toggles = it.toggles - done.toSet()) } }
    }

    /** Runs [work], logging a storage failure as false. */
    private suspend fun guarded(what: String, work: suspend () -> Any?): Boolean = try {
        work() != false
    } catch (e: CancellationException) {
        throw e
    } catch (e: IOException) {
        Log.w(TAG, "Offline shopping $what failed: ${e.javaClass.simpleName}")
        false
    }

    companion object {
        const val REFRESH_MILLIS = 5 * 60 * 1000L
        const val FLUSH_WAIT_MILLIS = 8_000L

        /** Not about the item: the session, a timeout or a rate limit. The check-off is tried again. */
        private val KEPT_STATUSES = setOf(401, 408, 429)
        private const val TAG = "OfflineShopping"
    }
}

/**
 * Whether [stored] may stay for [account] on [server]. Two account ids decide
 * it themselves; without both (a server older than P2-12), only a copy no
 * expiry has hidden stays, since a user sign-out wiped any other.
 */
internal fun sameAccount(stored: StoredShopping, server: String, account: String?): Boolean = when {
    stored.server != server -> false
    account != null && stored.accountId != null -> account == stored.accountId
    else -> stored.verified
}
