package com.pickel.pickarecipe.shopping

import android.util.Log
import com.pickel.pickarecipe.auth.SignedOut
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** How a [OfflineShopping.sync] ended. */
enum class SyncOutcome { Saved, Failed, Fenced }

/**
 * P2-12: keeps the last shopping list of the signed-in account for a cold
 * start without network. Fetched with the app's Bearer session after every
 * sign-in or restore, and when the app comes to the foreground online, at
 * most once per [REFRESH_MILLIS]. A user sign-out wipes it; an expiry hides
 * it until a fetch shows the same account is back.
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
        val list = when (val fetched = remote.list(server)) {
            is Remote.Ok -> fetched.value
            else -> return@withLock SyncOutcome.Failed
        }
        val saved = guarded("save") { store.edit(since) { StoredShopping(server, account, verified = true, clock(), list) } }
        if (saved) SyncOutcome.Saved else SyncOutcome.Fenced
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
