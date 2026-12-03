package com.pickel.pickarecipe.share

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.SessionManager
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.normaliseServerUrl
import java.io.IOException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** What the share sheet shows. [url] is the link being imported, shown so the user sees what was sent. */
sealed interface ShareState {
    /**
     * The link is shown; nothing is sent until the user taps Import. [switchedTo] is set when a
     * retry found another account or server than the first try's: the server the current
     * account is on, shown so the user sees where the import would go.
     */
    data class Confirm(val url: String, val switchedTo: String? = null) : ShareState

    data class Working(val url: String) : ShareState

    /** [jobId] on [server]: what Open shows. Both null only if a restore lost them. */
    data class Started(val url: String, val server: String? = null, val jobId: String? = null) : ShareState

    data object NoLink : ShareState

    data object SignedOut : ShareState

    data class Unreachable(val url: String) : ShareState

    /** PAR-068: the server asked for a longer wait than the sheet sits through; Retry honours the rest of it. */
    data class Busy(val url: String) : ShareState

    data object Refused : ShareState

    /** The saved server or sign-in could not be read. */
    data object StorageFailed : ShareState
}

/**
 * One import per share, and only after the user confirms it: the activity is
 * exported, so another app could launch it with a link of its choosing. A
 * recreated activity keeps this model, and a started import is remembered in
 * [saved] so a restored one never posts twice.
 * [session] resolves the session of the selected server and throws
 * [IOException] when it cannot be read.
 *
 * PAR-068: every post of one share carries the same `Idempotency-Key`, kept in [saved],
 * so a retry after a lost answer returns the first job. The server scopes keys per
 * account, so the key is bound to the account it was first sent for ([shareAccount]),
 * saved beside it: a try that finds another account or server drops both and goes
 * back to [ShareState.Confirm], and the user's tap mints a new key. Otherwise a lost
 * answer and an account switch would queue the import again in an account the user
 * never confirmed. A server that asks to wait
 * (409, 429, 503 with `Retry-After`) is waited for here while the wait is short;
 * a longer one shows [ShareState.Busy], and Retry waits out what is left of it.
 * [now] is a monotonic clock in milliseconds.
 */
class ShareViewModel(
    private val link: SharedLink,
    private val saved: SavedStateHandle,
    private val session: suspend () -> Session?,
    private val importer: suspend (server: String, url: String, key: String) -> ShareOutcome,
    private val newKey: () -> String = ::newIdempotencyKey,
    private val now: () -> Long = { System.nanoTime() / 1_000_000 },
) : ViewModel() {
    private val mutableState = MutableStateFlow(initial())
    val state: StateFlow<ShareState> = mutableState.asStateFlow()

    /** When the server's last `Retry-After` runs out, on [now]'s clock. */
    private var notBefore = Long.MIN_VALUE

    /** The user tapped Import. A second tap, or one after the import started, does nothing. */
    fun confirm() {
        (state.value as? ShareState.Confirm)?.let { run(it.url) }
    }

    /** Only after a failure worth repeating. */
    fun retry() {
        val url = (link as? SharedLink.Found)?.url ?: return
        when (state.value) {
            is ShareState.Unreachable, is ShareState.Busy, ShareState.StorageFailed -> run(url)
            else -> Unit
        }
    }

    private fun initial(): ShareState {
        val url = (link as? SharedLink.Found)?.url ?: return ShareState.NoLink
        if (saved.get<Boolean>(KEY_STARTED) != true) return ShareState.Confirm(url)
        return ShareState.Started(url, saved.get<String>(KEY_SERVER), saved.get<String>(KEY_JOB))
    }

    /**
     * One key per share and account: made on the first post and bound to [current]'s account,
     * reused by every retry and by a restored sheet while that account is the one in use.
     * Null when another account or server is in use now (or the account can't be told
     * apart): the key and its binding are dropped, and nothing may be sent without a new tap.
     */
    private fun key(current: Session): String? {
        val account = shareAccount(current)
        val key = saved.get<String>(KEY_IDEMPOTENCY) ?: return newKey().also {
            saved[KEY_IDEMPOTENCY] = it
            saved[KEY_ACCOUNT] = account
        }
        if (account != null && saved.get<String>(KEY_ACCOUNT) == account) return key
        saved.remove<String>(KEY_IDEMPOTENCY)
        saved.remove<String>(KEY_ACCOUNT)
        return null
    }

    private fun run(url: String) {
        mutableState.value = ShareState.Working(url)
        viewModelScope.launch { mutableState.value = post(url) }
    }

    /** The session is read again before every post, so one an auto-wait outlived is never used. */
    private suspend fun post(url: String): ShareState {
        var waits = 0
        while (true) {
            if (notBefore != Long.MIN_VALUE) delay(notBefore - now())
            val current = try {
                session()
            } catch (e: IOException) {
                return ShareState.StorageFailed
            } ?: return ShareState.SignedOut
            val key = key(current)
            if (key == null) {
                // The last Retry-After was the other account's.
                notBefore = Long.MIN_VALUE
                return ShareState.Confirm(url, switchedTo = current.server)
            }
            when (val outcome = importer(current.server, url, key)) {
                is ShareOutcome.Started -> {
                    saved[KEY_SERVER] = current.server
                    saved[KEY_JOB] = outcome.jobId
                    saved[KEY_STARTED] = true
                    return ShareState.Started(url, current.server, outcome.jobId)
                }
                is ShareOutcome.Busy -> {
                    val wait = outcome.retryAfterMillis
                    notBefore = now() + wait
                    if (wait > AUTO_WAIT_MILLIS || waits++ >= AUTO_WAITS) return ShareState.Busy(url)
                }
                ShareOutcome.SignedOut -> return ShareState.SignedOut
                ShareOutcome.Unreachable -> return ShareState.Unreachable(url)
                ShareOutcome.Refused -> return ShareState.Refused
            }
        }
    }

    internal companion object {
        const val KEY_STARTED = "share.started"
        const val KEY_SERVER = "share.server"
        const val KEY_JOB = "share.job"
        const val KEY_IDEMPOTENCY = "share.idempotencyKey"
        const val KEY_ACCOUNT = "share.idempotencyAccount"

        /** Waits up to this long happen behind the progress bar: a 409's 5 s fits, a 429's minute does not. */
        const val AUTO_WAIT_MILLIS = 10_000L

        /** Then [ShareState.Busy], so a server that keeps answering 409 cannot hold the sheet forever. */
        const val AUTO_WAITS = 3
    }
}

/**
 * Who a share's `Idempotency-Key` belongs to: the server's base URL and the account's stable
 * id. A server too old to send one gets the session's WebView profile instead: fixed for the
 * life of a sign-in and new for every sign-in without an id, so a switch always changes it
 * (and so does signing in again to the same account, which only asks once more). Null when
 * neither is known: such a session never reuses a key.
 */
internal fun shareAccount(session: Session): String? {
    val who = session.pair.accountId?.let { "account:$it" } ?: session.profile?.let { "profile:$it" } ?: return null
    return "${session.server.trimEnd('/')}\n$who"
}

/**
 * The session the share may use: the selected server's, read from disk when
 * startup has not run in this process yet. Startup selects the saved server
 * the same way; a stored pair for another server is never used.
 */
suspend fun selectedSession(sessions: SessionManager, servers: ServerStore): Session? {
    if (sessions.state.value.server == null) {
        val saved = servers.read()?.let(::normaliseServerUrl) ?: return null
        sessions.selectServer(saved)
    }
    val loaded = sessions.load()
    return loaded.session?.takeIf { it.server == loaded.server }
}
