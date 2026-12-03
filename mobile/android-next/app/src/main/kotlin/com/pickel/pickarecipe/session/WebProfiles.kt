package com.pickel.pickarecipe.session

import android.annotation.SuppressLint
import android.content.Context
import android.webkit.CookieManager
import android.webkit.WebView
import androidx.webkit.ProfileStore
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.pickel.pickarecipe.auth.Session
import java.io.IOException
import java.security.MessageDigest
import java.security.SecureRandom
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/**
 * The WebView profile of one account on one server: `p_` and the first 32 hex
 * digits of SHA-256(origin, newline, account id). Stable, so a re-sign-in
 * keeps the account's web storage (the P2-11 offline queue), and free of the
 * id itself.
 */
fun profileName(server: String, accountId: String): String =
    PREFIX + MessageDigest.getInstance("SHA-256").digest("$server\n$accountId".toByteArray()).hex().take(HEX_DIGITS)

/** The profile [session] uses: its account's, or its own random one from an older server. */
fun profileOf(session: Session): String? =
    session.localProfile?.let { PREFIX + it } ?: session.pair.accountId?.let { profileName(session.server, it) }

/** 32 random hex digits, for a session whose server sends no account id. */
fun randomProfileId(): String = ByteArray(HEX_DIGITS / 2).also(SecureRandom()::nextBytes).hex()

private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }

private const val PREFIX = "p_"
private const val HEX_DIGITS = 32

/** What [ProfileJanitor] keeps on disk: the profile the shell last used, and those waiting to be deleted. */
data class ProfileLedger(val last: String? = null, val doomed: Set<String> = emptySet())

/** Blocking; [ProfileJanitor] calls it on its I/O dispatcher only. */
interface ProfileLedgerStore {
    fun read(): ProfileLedger

    fun write(ledger: ProfileLedger)
}

/**
 * Deletes the WebView profiles of accounts that left the device, best effort:
 * isolation comes from each account having its own profile, so a delete that
 * fails only waits for the next [sweep]. A profile is deleted once no WebView
 * of it is alive ([inUse]); [delete] throws IllegalStateException while one
 * is. Sweeps run once the stored session is loaded, when a shell binds, and
 * whenever the last WebView of a profile is destroyed. Never deletes the
 * [current] profile, the last one bound, the signed-in session's ([keep]),
 * or anything not named by [profileName]: a ledger that failed to store a
 * bind can't cost the account in use its data.
 *
 * [delete], [inUse], [keep] and [current] belong to [main]; the ledger is
 * read and written on [io]. Nothing waits for a sweep. [retire] may be
 * called from any thread.
 */
class ProfileJanitor(
    private val store: ProfileLedgerStore,
    private val scope: CoroutineScope,
    private val io: CoroutineDispatcher,
    private val main: CoroutineDispatcher,
    private val inUse: (String) -> Boolean,
    private val delete: (String) -> Unit,
    private val keep: () -> String? = { null },
    private val log: (String) -> Unit = {},
) {
    /** The profile the running shell uses; set on [main] before its first WebView. */
    var current: String? = null

    private val mutex = Mutex()
    private var ledger: ProfileLedger? = null

    /** What the store last took; a ledger that differs is written again on every change. */
    private var written: ProfileLedger? = null

    /** A shell is about to use [profile]: the one used before it, of another account or server, is deleted. */
    fun bind(profile: String) {
        current = profile
        change { (last, doomed) ->
            current = profile // A retire queued before this bind may have cleared it.
            ProfileLedger(profile, (if (last != null && last != profile) doomed + last else doomed) - profile)
        }
    }

    /** Signed out of [profile]: its data goes once nothing uses it. */
    fun retire(profile: String) = change { (last, doomed) ->
        if (current == profile) current = null
        ProfileLedger(last.takeUnless { it == profile }, doomed + profile)
    }

    fun sweep() = change { it }

    private fun change(edit: (ProfileLedger) -> ProfileLedger) {
        scope.launch {
            mutex.withLock {
                val known = ledger ?: runCatching { withContext(io) { store.read() } }.getOrNull()?.also { written = it }
                var next = edit(known ?: ProfileLedger())
                val gone = withContext(main) {
                    (next.doomed - setOfNotNull(next.last, current, keep())).filter(::tryDelete).toSet()
                }
                next = next.copy(doomed = next.doomed - gone)
                ledger = next
                if (next != written) {
                    // A write that fails is retried with the next change; the deletes are retried anyway.
                    runCatching { withContext(io) { store.write(next) } }
                        .onSuccess { written = next }
                        .onFailure { log("profile ledger not written") }
                }
            }
        }
    }

    /** True once [name] is gone or never was ours to keep. */
    private fun tryDelete(name: String): Boolean {
        if (!name.startsWith(PREFIX)) return true
        if (inUse(name)) return false
        return try {
            delete(name)
            true
        } catch (e: IllegalStateException) {
            log("profile still in use; retried later")
            false
        } catch (e: RuntimeException) {
            log("profile delete failed: ${e.javaClass.simpleName}; retried later")
            false
        }
    }
}

/** The live WebViews per profile, from build until destroy() returns. Main thread only. */
class WebViewCensus(private val onEmpty: (String) -> Unit) {
    private val live = HashMap<String, Int>()

    fun born(profile: String) {
        live[profile] = (live[profile] ?: 0) + 1
    }

    fun died(profile: String) {
        val left = (live[profile] ?: return) - 1
        if (left > 0) {
            live[profile] = left
        } else {
            live.remove(profile)
            onEmpty(profile)
        }
    }

    fun inUse(profile: String) = profile in live
}

/** [ProfileJanitor]'s ledger in SharedPreferences; called off the main thread. */
class PrefsProfileLedger(context: Context) : ProfileLedgerStore {
    private val prefs = context.applicationContext.getSharedPreferences("web_profiles", Context.MODE_PRIVATE)

    override fun read() = ProfileLedger(prefs.getString(LAST, null), prefs.getStringSet(DOOMED, null).orEmpty().toSet())

    @SuppressLint("UseKtx") // The KTX edit drops commit()'s result.
    override fun write(ledger: ProfileLedger) {
        if (!prefs.edit().putString(LAST, ledger.last).putStringSet(DOOMED, ledger.doomed).commit()) throw IOException("not stored")
    }

    private companion object {
        const val LAST = "last"
        const val DOOMED = "doomed"
    }
}

/** Main thread. Throws without MULTI_PROFILE, where no shell runs: nothing may fall back to the default profile. */
fun profileCookies(name: String): CookieManager =
    if (WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)) {
        ProfileStore.getInstance().getOrCreateProfile(name).cookieManager
    } else {
        throw IllegalStateException("WebView has no profiles")
    }

/** Main thread, before anything else touches [view]; throws as [profileCookies] does. */
fun bindProfile(view: WebView, name: String) {
    if (WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)) {
        WebViewCompat.setProfile(view, name)
    } else {
        throw IllegalStateException("WebView has no profiles")
    }
}

/** Main thread. Without MULTI_PROFILE no profile of ours exists, so there is nothing to delete. */
fun deleteWebProfile(name: String) {
    if (WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)) ProfileStore.getInstance().deleteProfile(name)
}
