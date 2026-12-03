package com.pickel.pickarecipe.launch

import android.util.Log
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.pickel.pickarecipe.auth.AuthResult
import com.pickel.pickarecipe.auth.AuthTransport
import com.pickel.pickarecipe.auth.SessionManager
import com.pickel.pickarecipe.server.AuthOptions
import com.pickel.pickarecipe.server.Handshake
import com.pickel.pickarecipe.server.HandshakeClient
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.authOptions
import com.pickel.pickarecipe.server.hasServerSubPath
import com.pickel.pickarecipe.server.normaliseServerUrl
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient

sealed interface LaunchState {
    data object Reading : LaunchState

    /**
     * [subPath]: the address parsed, but is under a sub-path the web app can't serve from yet.
     * [canCancel]: a saved server exists to go back to.
     */
    data class Picker(
        val input: String = "",
        val invalid: Boolean = false,
        val subPath: Boolean = false,
        val canCancel: Boolean = false,
    ) : LaunchState

    /** [baseUrl] is shown, so a rewrite such as a dropped `user@` prefix is visible. */
    data class Checking(val baseUrl: String) : LaunchState

    data object Saving : LaunchState

    data class Blocked(val reason: BlockReason, val playFailed: Boolean = false) : LaunchState

    /** Checking a stored session, or signing out. */
    data class Working(val signingOut: Boolean = false) : LaunchState

    /** [to] passed its checks; switching signs out of [from] first. */
    data class ConfirmServerChange(val from: String, val to: String) : LaunchState

    /** The sign-in screen; [canRetry] offers Try again. */
    data class SignIn(
        val baseUrl: String,
        val options: AuthOptions,
        val problem: SignInProblem? = null,
        val canRetry: Boolean = false,
    ) : LaunchState

    data class Ready(val baseUrl: String) : LaunchState
}

enum class SignInProblem { RestoreFailed }

/** Why LaunchActivity started: a cold start, or Main's Sign out or Change server. */
enum class LaunchEntry { Start, SignOut, ChangeServer }

/**
 * Startup: read the saved server, check it, commit it, check the WebView, then
 * restore or sign in. One attempt runs at a time; starting another cancels it,
 * so a superseded attempt never writes state. [sessions] is the only writer of
 * credentials, and nothing hands off unless the generation `/me` vouched for
 * is still current. A server under a sub-path is refused unless
 * [subPathsSupported].
 */
class LaunchViewModel(
    private val store: ServerStore,
    private val client: HandshakeClient,
    private val sessions: SessionManager,
    private val auth: AuthTransport,
    private val authorized: OkHttpClient,
    private val webViewSupported: () -> Boolean,
    private val versionCode: Int,
    private val debug: Boolean,
    private val subPathsSupported: Boolean = false,
    entry: LaunchEntry = LaunchEntry.Start,
) : ViewModel() {
    private val mutableState = MutableStateFlow<LaunchState>(LaunchState.Reading)
    val state: StateFlow<LaunchState> = mutableState.asStateFlow()

    private var job: Job? = null
    private var saved: String? = null
    private var candidate = ""
    private var retryAction: () -> Unit = {}
    private var confirming: Handshake? = null

    private val savedUrl get() = saved?.let(::normaliseServerUrl)

    /** The saved server a Cancel goes back to; never one this build refuses. */
    private val cancelTarget get() = savedUrl?.takeUnless(::refused)

    init {
        when (entry) {
            LaunchEntry.Start -> start { readSaved() }
            LaunchEntry.SignOut -> start { signOut() }
            LaunchEntry.ChangeServer -> start { readSaved(pick = true) }
        }
    }

    fun submit(input: String) {
        val url = normaliseServerUrl(input)
        val busy = mutableState.value.let { it is LaunchState.Checking || it == LaunchState.Saving }
        when {
            url == null -> mutableState.value = LaunchState.Picker(input, invalid = true, canCancel = cancelTarget != null)
            refused(url) -> mutableState.value = LaunchState.Picker(input, subPath = true, canCancel = cancelTarget != null)
            // A second tap before the picker goes away must not start a second request.
            busy && url == candidate -> Unit
            else -> start { check(url) }
        }
    }

    /** Ignored while work runs, so a double tap sends one request. */
    fun retry() {
        if (job?.isActive != true) retryAction()
    }

    /** Back to the picker with the last address tried; the saved one and its session stay until another passes. */
    fun changeServer() {
        job?.cancel()
        mutableState.value = LaunchState.Picker(candidate, canCancel = cancelTarget != null)
    }

    /** Picker or confirmation Cancel: recheck the saved server, revoking nothing; a refused one leaves only the picker. */
    fun cancelServerChange() {
        cancelTarget?.let { url -> start { check(url) } } ?: changeServer()
    }

    fun confirmServerChange() {
        val confirm = mutableState.value as? LaunchState.ConfirmServerChange ?: return
        val handshake = confirming ?: return
        if (job?.isActive != true) start { switchTo(confirm.to, handshake) }
    }

    fun playStoreUnavailable() {
        (mutableState.value as? LaunchState.Blocked)?.let { mutableState.value = it.copy(playFailed = true) }
    }

    private fun refused(url: String) = !subPathsSupported && hasServerSubPath(url)

    private fun start(work: suspend () -> Unit) {
        job?.cancel()
        job = viewModelScope.launch { work() }
    }

    private fun block(reason: BlockReason, retry: () -> Unit) {
        retryAction = retry
        mutableState.value = LaunchState.Blocked(reason)
    }

    /** Runs [work]; on failure blocks on [BlockReason.AuthStorage], whose Try again runs [retry]. */
    private suspend fun <T : Any> storage(retry: suspend () -> Unit, work: suspend () -> T): T? =
        attempt(work).getOrElse {
            block(BlockReason.AuthStorage) { start { retry() } }
            null
        }

    private suspend fun readSaved(pick: Boolean = false) {
        mutableState.value = LaunchState.Reading
        val value = attempt { store.read() }.getOrElse { return block(BlockReason.StorageRead) { start { readSaved(pick) } } }
        saved = value
        val url = value?.let(::normaliseServerUrl)
        when {
            value == null -> mutableState.value = LaunchState.Picker()
            // The stored text is never shown: it might hold credentials.
            url == null -> mutableState.value = LaunchState.Picker(invalid = true)
            refused(url) -> mutableState.value = LaunchState.Picker(url, subPath = true)
            pick -> {
                candidate = url
                mutableState.value = LaunchState.Picker(url, canCancel = true)
            }
            else -> check(url)
        }
    }

    private suspend fun check(url: String) {
        candidate = url
        mutableState.value = LaunchState.Checking(url)
        when (val verdict = StartupGate.evaluate(client.fetch(url), versionCode, debug)) {
            is GateVerdict.Blocked -> block(verdict.reason) { start { check(url) } }
            is GateVerdict.Compatible -> {
                if (verdict.skippedMinBuild) Log.i(TAG, "Debug build: ignoring the server's minimum Android build")
                commit(url, verdict.handshake)
            }
        }
    }

    private suspend fun commit(url: String, handshake: Handshake) {
        val current = savedUrl
        // An equivalent address is the same server: nothing to confirm or revoke.
        if (current != null && current != url) {
            confirming = handshake
            mutableState.value = LaunchState.ConfirmServerChange(current, url)
        } else {
            save(url, handshake)
        }
    }

    /**
     * Ends the old server's session there before the new address is saved; a failed save retries only the save.
     * Loads first: startup may not have read the stored pair yet.
     */
    private suspend fun switchTo(url: String, handshake: Handshake) {
        mutableState.value = LaunchState.Working(signingOut = true)
        storage({ switchTo(url, handshake) }) {
            sessions.load()
            sessions.signOut()
        } ?: return
        save(url, handshake)
    }

    private suspend fun save(url: String, handshake: Handshake) {
        if (url != saved) {
            mutableState.value = LaunchState.Saving
            attempt { store.save(url) }.onFailure { return block(BlockReason.StorageWrite) { start { save(url, handshake) } } }
            saved = url
        }
        checkWebView(url, handshake)
    }

    private suspend fun checkWebView(url: String, handshake: Handshake) {
        if (!webViewSupported()) return block(BlockReason.WebView) { start { checkWebView(url, handshake) } }
        val options = handshake.authOptions()
        // A saved pair stays; no auth traffic until the server offers a method.
        when {
            !options.mobileAuth -> block(BlockReason.MobileAuthUnavailable) { start { check(url) } }
            !options.localAuth && !options.oidc -> block(BlockReason.NoAuthMethods) { start { check(url) } }
            else -> restore(url, options)
        }
    }

    private suspend fun restore(url: String, options: AuthOptions) {
        mutableState.value = LaunchState.Working()
        val snapshot = storage({ restore(url, options) }) {
            sessions.selectServer(url)
            val loaded = sessions.load()
            // Another server's pair is ended there, never sent to this one.
            if (loaded.session != null && loaded.session.server != url) {
                mutableState.value = LaunchState.Working(signingOut = true)
                sessions.signOut()
                sessions.state.value
            } else {
                loaded
            }
        } ?: return
        if (snapshot.session == null) showSignIn(url, options) else verify(url, options, snapshot.generation)
    }

    /** `/me` for the stored session of [generation]. A pair that can't be checked stays, with Try again. */
    private suspend fun verify(url: String, options: AuthOptions, generation: Long) {
        mutableState.value = LaunchState.Working()
        val result = auth.me(url, authorized)
        val now = sessions.state.value
        when {
            // Expired during the check, or signed out or replaced meanwhile.
            now.generation != generation || now.session == null -> showSignIn(url, options)
            result is AuthResult.Ok -> mutableState.value = LaunchState.Ready(url)
            else -> showSignIn(url, options, SignInProblem.RestoreFailed) { start { verify(url, options, generation) } }
        }
    }

    /** Main's Sign out: ends the session on its server, clears the device even offline, then starts over. */
    private suspend fun signOut() {
        mutableState.value = LaunchState.Working(signingOut = true)
        storage({ signOut() }) {
            sessions.load()
            sessions.signOut()
        } ?: return
        readSaved()
    }

    private fun showSignIn(
        url: String,
        options: AuthOptions,
        problem: SignInProblem? = null,
        retry: (() -> Unit)? = null,
    ) {
        // TODO(P1-2 PR 3b, PR 4): the password form, then the browser sign-in for an OIDC-only server.
        if (!options.localAuth) return block(BlockReason.NoAuthMethods) { start { check(url) } }
        retryAction = retry ?: {}
        mutableState.value = LaunchState.SignIn(url, options, problem, retry != null)
    }

    private suspend fun <T> attempt(action: suspend () -> T): Result<T> = try {
        Result.success(action())
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Result.failure(e)
    }

    private companion object {
        const val TAG = "LaunchViewModel"
    }
}
