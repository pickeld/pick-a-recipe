package com.pickel.pickarecipe.session

import android.annotation.SuppressLint
import android.content.Context
import android.webkit.CookieManager
import android.webkit.WebView
import androidx.webkit.ProfileStore
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.pickel.pickarecipe.auth.SessionProfiles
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
 * The key [ProfileJanitor] files an account under: the first 32 hex digits of
 * SHA-256(origin, newline, account id), so the ledger holds no account id.
 */
fun accountKey(server: String, accountId: String): String =
    MessageDigest.getInstance("SHA-256").digest("$server\n$accountId".toByteArray()).hex().take(HEX_DIGITS)

/** A fresh physical profile: `p_` and 32 random hex digits. Never one used before, so nothing retired comes back. */
fun newProfileName(): String = PREFIX + ByteArray(HEX_DIGITS / 2).also(SecureRandom()::nextBytes).hex()

private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }

private const val PREFIX = "p_"
private const val HEX_DIGITS = 32

/**
 * What [ProfileJanitor] keeps on disk: the profile the shell last used, those
 * waiting to be deleted, and each account's current profile ([accountKey] to
 * name). An account keeps its profile across an expiry; a retirement drops
 * the entry, so its next sign-in gets a new one.
 */
data class ProfileLedger(
    val last: String? = null,
    val doomed: Set<String> = emptySet(),
    val accounts: Map<String, String> = emptyMap(),
)

/** Blocking. [read] never throws; [write] throws IOException when the ledger isn't stored. */
interface ProfileLedgerStore {
    fun read(): ProfileLedger

    fun write(ledger: ProfileLedger)
}

/**
 * Allocates WebView profiles and deletes those of accounts that left the
 * device, best effort: isolation comes from each sign-in after a retirement
 * getting a profile never used before, so a delete that fails only waits.
 *
 * Chromium keeps a profile loaded until the process ends, and
 * `ProfileStore.deleteProfile` throws for a loaded one ([loaded]), so a
 * profile retired in this process is deleted at a later cold start, before
 * anything loads it. A retired profile is never handed out again.
 * Never deletes the [current] profile, the last one bound, the signed-in
 * session's ([keep]), or anything without our prefix. A profile holds its
 * cookies, storage and HTTP cache, so retiring it is the whole sign-out purge.
 *
 * The ledger is read once, on first use, and every change applies in memory
 * at once, so a sign-in right after a sign-out already sees the retirement;
 * writes go out on [io], deletes run on [main], and nothing waits for a delete.
 */
class ProfileJanitor(
    private val store: ProfileLedgerStore,
    private val scope: CoroutineScope,
    private val io: CoroutineDispatcher,
    private val main: CoroutineDispatcher,
    private val loaded: (String) -> Boolean,
    private val delete: (String) -> Unit,
    private val keep: () -> String? = { null },
    private val log: (String) -> Unit = {},
) : SessionProfiles {
    /** The profile the running shell uses; set on [main] before its first WebView. */
    @Volatile var current: String? = null

    private val lock = Any()
    private var state: ProfileLedger? = null
    private val pass = Mutex()

    /** What the store last took; under [pass]. */
    @Volatile private var written: ProfileLedger? = null

    private fun <T> edit(change: (ProfileLedger) -> Pair<ProfileLedger, T>): T = synchronized(lock) {
        val (next, result) = change(state ?: store.read().also { written = it })
        state = next
        result
    }

    /**
     * The profile for a new session: the account's current one, kept across an
     * expiry, or a new one; always new without an account id. Stored before it
     * returns; throws IOException when it can't be, so no session uses a
     * profile the ledger doesn't know.
     */
    override suspend fun profileFor(server: String, accountId: String?): String {
        val name = if (accountId == null) {
            newProfileName()
        } else {
            val key = accountKey(server, accountId)
            edit { ledger ->
                val name = ledger.accounts[key] ?: newProfileName()
                ledger.copy(accounts = ledger.accounts + (key to name)) to name
            }
        }
        if (!stored()) throw IOException("profile ledger not stored")
        return name
    }

    /** A shell is about to use [profile]: the one used before it, of another account or server, is retired. */
    fun bind(profile: String) {
        current = profile
        edit { ledger ->
            val previous = ledger.last?.takeIf { it != profile }
            (previous?.let { doom(ledger, it) } ?: ledger).copy(last = profile) to Unit
        }
        schedule()
    }

    /** Signed out of [profile]: never handed out again, and deleted at a start that hasn't loaded it. */
    override fun retire(profile: String) {
        if (current == profile) current = null
        edit { doom(it, profile).let { next -> next.copy(last = next.last.takeUnless { it == profile }) } to Unit }
        schedule()
    }

    fun sweep() = schedule()

    private fun doom(ledger: ProfileLedger, profile: String) =
        ledger.copy(doomed = ledger.doomed + profile, accounts = ledger.accounts.filterValues { it != profile })

    private fun schedule() {
        scope.launch {
            pass.withLock {
                val (doomed, last) = edit { it to (it.doomed to it.last) }
                val gone = withContext(main) { (doomed - setOfNotNull(last, current, keep())).filter(::tryDelete).toSet() }
                if (gone.isNotEmpty()) edit { it.copy(doomed = it.doomed - gone) to Unit }
                write()
            }
        }
    }

    /** True once the ledger as it is now, every retirement so far included, is stored. */
    override suspend fun stored(): Boolean = pass.withLock { write() }

    /** Under [pass]. A write that fails is retried with the next change. */
    private suspend fun write(): Boolean {
        val next = synchronized(lock) { state } ?: return true
        if (next == written) return true
        return runCatching { withContext(io) { store.write(next) } }
            .onSuccess { written = next }
            .onFailure { log("profile ledger not written") }
            .isSuccess
    }

    /** True once [name] is gone or never was ours to keep. */
    private fun tryDelete(name: String): Boolean {
        if (!name.startsWith(PREFIX)) return true
        if (loaded(name)) return false
        return try {
            delete(name)
            true
        } catch (e: IllegalStateException) {
            log("profile still loaded; retried at a later start")
            false
        } catch (e: RuntimeException) {
            log("profile delete failed: ${e.javaClass.simpleName}; retried later")
            false
        }
    }
}

/** Every profile this process has loaded; Chromium keeps them until the process ends. Main thread. */
object LoadedProfiles {
    private val names = HashSet<String>()

    fun add(name: String) {
        names += name
    }

    operator fun contains(name: String) = name in names
}

/** [ProfileJanitor]'s ledger in SharedPreferences; called off the main thread. */
class PrefsProfileLedger(context: Context) : ProfileLedgerStore {
    private val prefs = context.applicationContext.getSharedPreferences("web_profiles", Context.MODE_PRIVATE)

    override fun read() = ProfileLedger(
        prefs.getString(LAST, null),
        prefs.getStringSet(DOOMED, null).orEmpty().toSet(),
        prefs.getStringSet(ACCOUNTS, null).orEmpty().mapNotNull { entry ->
            entry.split('=', limit = 2).takeIf { it.size == 2 }?.let { (key, name) -> key to name }
        }.toMap(),
    )

    @SuppressLint("UseKtx") // The KTX edit drops commit()'s result.
    override fun write(ledger: ProfileLedger) {
        val accounts = ledger.accounts.map { (key, name) -> "$key=$name" }.toSet()
        val stored = prefs.edit().putString(LAST, ledger.last).putStringSet(DOOMED, ledger.doomed).putStringSet(ACCOUNTS, accounts).commit()
        if (!stored) throw IOException("not stored")
    }

    private companion object {
        const val LAST = "last"
        const val DOOMED = "doomed"
        const val ACCOUNTS = "accounts"
    }
}

/** Main thread. Throws without MULTI_PROFILE, where no shell runs: nothing may fall back to the default profile. */
fun profileCookies(name: String): CookieManager =
    if (WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)) {
        ProfileStore.getInstance().getOrCreateProfile(name).also { LoadedProfiles.add(name) }.cookieManager
    } else {
        throw IllegalStateException("WebView has no profiles")
    }

/** Main thread, before anything else touches [view]; throws as [profileCookies] does. */
fun bindProfile(view: WebView, name: String) {
    if (WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)) {
        LoadedProfiles.add(name)
        WebViewCompat.setProfile(view, name)
    } else {
        throw IllegalStateException("WebView has no profiles")
    }
}

/** Main thread; throws IllegalStateException for a profile this process loaded. Without MULTI_PROFILE no profile of ours exists. */
fun deleteWebProfile(name: String) {
    if (WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)) ProfileStore.getInstance().deleteProfile(name)
}
