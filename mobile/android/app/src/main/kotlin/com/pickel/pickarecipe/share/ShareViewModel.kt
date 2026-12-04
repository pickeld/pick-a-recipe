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

/** What the share sheet shows. [item] is what is being imported: a link is shown so the user sees what was sent. */
sealed interface ShareState {
    /**
     * The link is shown; nothing is sent until the user taps Import. [switchedTo] is set when a
     * retry found another account or server than the first try's: the server the current
     * account is on, shown so the user sees where the import would go.
     */
    data class Confirm(val item: Shared, val switchedTo: String? = null) : ShareState

    data class Working(val item: Shared) : ShareState

    /** [jobId] on [server]: what Open shows. Both null only if a restore lost them. */
    data class Started(val item: Shared, val server: String? = null, val jobId: String? = null) : ShareState

    /** Shared files staged as [token] on [server]: the app opens `/import/<token>/options` to review them. */
    data class Staged(val server: String, val token: String) : ShareState

    data object NoLink : ShareState

    data object SignedOut : ShareState

    data class Unreachable(val item: Shared) : ShareState

    /**
     * PAR-068: the server asked for a longer wait than the sheet sits through; Retry honours the rest of it.
     * [earlierTry]: a video's earlier upload of this share still holds its key ([ShareOutcome.Busy.earlierTry]).
     */
    data class Busy(val item: Shared, val earlierTry: Boolean = false) : ShareState

    data object Refused : ShareState

    /** Shared files that were not, or can't be, imported; final. [limit] as in [ShareOutcome.Failed]. */
    data class Failed(val problem: FileProblem, val limit: Long? = null) : ShareState

    /** The saved server or sign-in could not be read. */
    data object StorageFailed : ShareState
}

/**
 * One import per share, and only after the user confirms it: the activity is
 * exported, so another app could launch it with a link or files of its choosing. A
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
 * never confirmed. A shared video carries the key too; photos and PDFs go to endpoints without
 * keys, and the binding still holds, so a switch never uploads them to an account the user
 * didn't confirm. A server that asks to wait
 * (409, 429, 503 with `Retry-After`) is waited for here while the wait is short;
 * a longer one shows [ShareState.Busy], and Retry waits out what is left of it.
 * [now] is a monotonic clock in milliseconds.
 *
 * A video's size is not checked here: only the server's `GET /api/jobs/upload` says its cap, and
 * the upload asks it and refuses a larger file before sending any of it.
 * Shared files are never kept here, only read from the share's intent: a restored sheet that
 * lost its read grant shows [FileProblem.Unreadable] on the next tap instead of retrying. An
 * upload cut off by process death is never restarted by itself: the restored sheet asks again,
 * and the kept key makes a repeat of one the server did queue return that job.
 * A video's [importer] runs it in [VideoUploadService], which outlives this model and waits out
 * short `Retry-After`s itself, so a video's Busy is shown at once. Its Retry hands what is left
 * of the wait to the service as `waitMillis` and starts it at once, on the tap: a wait here
 * would start it from the background after Home, which Android refuses on 12+, or never if
 * the sheet closed meanwhile. Every other import gets 0, since the wait happened here.
 */
class ShareViewModel(
    /** What was shared, as the intent gave it. */
    val shared: Shared,
    private val saved: SavedStateHandle,
    private val session: suspend () -> Session?,
    private val importer: suspend (server: String, item: Shared, key: String, waitMillis: Long) -> ShareOutcome,
    private val newKey: () -> String = ::newIdempotencyKey,
    private val now: () -> Long = { System.nanoTime() / 1_000_000 },
) : ViewModel() {
    private val mutableState = MutableStateFlow(initial())
    val state: StateFlow<ShareState> = mutableState.asStateFlow()

    /** This share's `Idempotency-Key`, once the first post made one. */
    val shareKey: String? get() = saved.get<String>(KEY_IDEMPOTENCY)

    /** When the server's last `Retry-After` runs out, on [now]'s clock. */
    private var notBefore = Long.MIN_VALUE

    /** The user tapped Import. A second tap, or one after the import started, does nothing. */
    fun confirm() {
        (state.value as? ShareState.Confirm)?.let { run(it.item) }
    }

    /** Only after a failure worth repeating. */
    fun retry() {
        when (state.value) {
            is ShareState.Unreachable, is ShareState.Busy, ShareState.StorageFailed -> run(shared)
            else -> Unit
        }
    }

    private fun initial(): ShareState {
        when (shared) {
            Shared.None -> return ShareState.NoLink
            Shared.Unsupported -> return ShareState.Failed(FileProblem.Unsupported)
            else -> Unit
        }
        if (saved.get<Boolean>(KEY_STARTED) != true) return ShareState.Confirm(shared)
        val server = saved.get<String>(KEY_SERVER)
        val token = saved.get<String>(KEY_TOKEN)
        if (server != null && token != null) return ShareState.Staged(server, token)
        return ShareState.Started(shared, server, saved.get<String>(KEY_JOB))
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

    private fun run(item: Shared) {
        mutableState.value = ShareState.Working(item)
        viewModelScope.launch { mutableState.value = post(item) }
    }

    /** The session is read again before every post, so one an auto-wait outlived is never used. */
    private suspend fun post(item: Shared): ShareState {
        var waits = 0
        while (true) {
            val wait = if (notBefore == Long.MIN_VALUE) 0L else (notBefore - now()).coerceAtLeast(0)
            if (item !is Shared.Video && wait > 0) delay(wait)
            val current = try {
                session()
            } catch (e: IOException) {
                return ShareState.StorageFailed
            } ?: return ShareState.SignedOut
            val key = key(current)
            if (key == null) {
                // The last Retry-After was the other account's.
                notBefore = Long.MIN_VALUE
                return ShareState.Confirm(item, switchedTo = current.server)
            }
            notBefore = Long.MIN_VALUE
            when (val outcome = importer(current.server, item, key, if (item is Shared.Video) wait else 0L)) {
                is ShareOutcome.Started -> {
                    saved[KEY_SERVER] = current.server
                    saved[KEY_JOB] = outcome.jobId
                    saved[KEY_STARTED] = true
                    return ShareState.Started(item, current.server, outcome.jobId)
                }
                is ShareOutcome.Staged -> {
                    saved[KEY_SERVER] = current.server
                    saved[KEY_TOKEN] = outcome.token
                    saved[KEY_STARTED] = true
                    return ShareState.Staged(current.server, outcome.token)
                }
                is ShareOutcome.Failed -> return ShareState.Failed(outcome.problem, outcome.limit)
                is ShareOutcome.Busy -> {
                    val wait = outcome.retryAfterMillis
                    notBefore = now() + wait
                    if (item is Shared.Video || wait > AUTO_WAIT_MILLIS || waits++ >= AUTO_WAITS) return ShareState.Busy(item, outcome.earlierTry)
                }
                ShareOutcome.SignedOut -> return ShareState.SignedOut
                ShareOutcome.Unreachable -> return ShareState.Unreachable(item)
                ShareOutcome.Refused -> return ShareState.Refused
            }
        }
    }

    internal companion object {
        const val KEY_STARTED = "share.started"
        const val KEY_SERVER = "share.server"
        const val KEY_JOB = "share.job"
        const val KEY_TOKEN = "share.stagedToken"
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
