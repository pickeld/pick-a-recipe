package com.pickel.pickarecipe.launch

import android.os.SystemClock
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.pickel.pickarecipe.auth.AuthCallback
import com.pickel.pickarecipe.auth.AuthResult
import com.pickel.pickarecipe.auth.AuthTicket
import com.pickel.pickarecipe.auth.AuthTransport
import com.pickel.pickarecipe.auth.BeginResult
import com.pickel.pickarecipe.auth.BrowserOutcome
import com.pickel.pickarecipe.auth.BrowserRequest
import com.pickel.pickarecipe.auth.CallbackProblem
import com.pickel.pickarecipe.auth.InstallResult
import com.pickel.pickarecipe.auth.OidcSignIn
import com.pickel.pickarecipe.auth.SessionManager
import com.pickel.pickarecipe.auth.SignInCompletion
import com.pickel.pickarecipe.auth.TokenPair
import com.pickel.pickarecipe.auth.parseAuthCallback
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.server.AuthOptions
import com.pickel.pickarecipe.server.Handshake
import com.pickel.pickarecipe.server.HandshakeClient
import com.pickel.pickarecipe.server.LegacyImport
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.authOptions
import com.pickel.pickarecipe.server.hasServerSubPath
import com.pickel.pickarecipe.server.normaliseServerUrl
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.Authenticator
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

    /** [server]: the address whose check failed, for P2-12's offline shopping screen. */
    data class Blocked(val reason: BlockReason, val playFailed: Boolean = false, val server: String? = null) : LaunchState

    /** Checking a stored session, exchanging a claimed browser callback's code, or signing out. */
    data class Working(val signingOut: Boolean = false) : LaunchState

    /** [to] passed its checks; switching signs out of [from] first, discarding [unsynced] offline check-offs. */
    data class ConfirmServerChange(val from: String, val to: String, val unsynced: Int = 0) : LaunchState

    /** P2-12: a sign-out would discard [unsynced] offline check-offs that could not be sent. */
    data class ConfirmSignOut(val unsynced: Int) : LaunchState

    /**
     * The sign-in form: password when [AuthOptions.localAuth], the browser
     * when [AuthOptions.oidc]. [busy] while a submit and its `/me` run;
     * [locked] after a 429 until its Retry-After passes; [serverText] is that
     * 429's text, shown as it is; [canRetry] offers Try again. [ssoProblem]:
     * how the last browser sign-in ended; [ssoName]: the server's provider
     * name, for display only. [upgraded]: the server came from the replaced
     * Flutter app, so the user is told to sign in again, until it is dismissed.
     */
    data class SignIn(
        val baseUrl: String,
        val options: AuthOptions,
        val problem: SignInProblem? = null,
        val serverText: String? = null,
        val canRetry: Boolean = false,
        val busy: Boolean = false,
        val locked: Boolean = false,
        val ssoProblem: CallbackProblem? = null,
        val ssoName: String? = null,
        val upgraded: Boolean = false,
    ) : LaunchState

    /** The browser sign-in: asking for its login URL, then [waiting] for the browser. Cancel abandons it. */
    data class Browser(val baseUrl: String, val options: AuthOptions, val waiting: Boolean = false) : LaunchState

    data class Ready(val baseUrl: String) : LaunchState
}

enum class SignInProblem { RestoreFailed, InvalidCredentials, SsoOnly, SetupRequired, SetupOpenFailed, RateLimited, Unavailable, Failed }

/** One-shot requests to LaunchActivity, which owns the browser. Never replayed to a recreated activity. */
sealed interface BrowserEffect {
    /** Open [request] in the browser once. */
    data class Open(val request: BrowserRequest) : BrowserEffect

    /** The callback LaunchActivity forwarded was answered: [claimed] unless it was ignored. */
    data class Handled(val claimed: Boolean) : BrowserEffect
}

/** Why LaunchActivity started: a cold start, or Main's Sign out or Change server. */
enum class LaunchEntry { Start, SignOut, ChangeServer }

/**
 * Startup: read the saved server, check it, commit it, check the WebView, then
 * restore or sign in. Every operation that can touch the session runs through
 * one queue, one at a time: a user intent cancels the queued and running
 * cancellable work first, which stops short of any commit, while callbacks,
 * browser outcomes and abandons are never cancelled, so whatever follows waits
 * for them. [sessions] is the only writer of credentials and fences stale
 * tickets itself; nothing hands off unless the generation `/me` vouched for is
 * still current. A server under a sub-path is refused unless [subPathsSupported].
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
    private val clock: () -> Long = SystemClock::elapsedRealtime,
    /** P2-12: the session for this server was just restored or signed in; may send queued check-offs first. */
    private val onReady: suspend (String) -> Unit = {},
    private val signOutGuard: SignOutGuard = SignOutGuard.None,
    /** Takes over the Flutter app's server once, before the first read. */
    private val legacy: LegacyImport = LegacyImport.None,
    /** P3-2: the handshake a server passed the gate with, for the shell's resume checks. */
    private val onCompatible: (String, Handshake) -> Unit = { _, _ -> },
    /** P2-9: runs while the session still works, before a sign-out or a server switch ends it; must not throw. */
    private val beforeSignOut: suspend () -> Unit = {},
) : ViewModel() {
    private val mutableState = MutableStateFlow<LaunchState>(LaunchState.Reading)
    val state: StateFlow<LaunchState> = mutableState.asStateFlow()

    /** Held by the running operation: at most one runs at a time, in the order they were queued. */
    private val serial = Mutex()

    /** Queued or running operations, and those a new user intent cancels. Main thread only. */
    private val ops = mutableSetOf<Job>()
    private val cancellable = mutableSetOf<Job>()

    private var saved: String? = null
    private var candidate = ""
    private var retryAction: () -> Unit = {}
    private var confirming: Handshake? = null
    private var unlock: Job? = null
    private var upgradeNote = false

    /** The imported server: the note is only for its sign-in form. */
    private var noteServer: String? = null

    /** Per server, the [clock] time a 429's Retry-After passes; it outlives the form. */
    private val lockedUntil = mutableMapOf<String, Long>()
    private val autofillEvents = Channel<Boolean>(Channel.BUFFERED)

    /** One-shot: true commits the Autofill context after a valid password 200, false cancels it. */
    val autofill: Flow<Boolean> = autofillEvents.receiveAsFlow()

    private val browserEvents = Channel<BrowserEffect>(Channel.BUFFERED)

    /** One-shot, for LaunchActivity's BrowserSignInLauncher. */
    val browserEffects: Flow<BrowserEffect> = browserEvents.receiveAsFlow()

    // Claims need a selected server, so the gate's options are this server's.
    private val oidc = OidcSignIn(sessions, auth, acceptPair = { ticket, pair ->
        acceptPair(ticket, pair, gateOptions ?: AuthOptions(mobileAuth = true, localAuth = false, oidc = true))
    })

    /** The browser attempt this process opened last; gone after process death, when only its stored record remains. */
    private var request: BrowserRequest? = null

    /** The server [SessionManager.selectServer] and [SessionManager.load] ran for: only then is a callback answered. */
    private var gate: String? = null
    private var gateOptions: AuthOptions? = null

    /**
     * Callbacks waiting to be answered, in order, one per state: those that
     * match the stored attempt, and those that arrived before it was read,
     * which wait for that one shared read to be judged. None is turned away
     * for arriving late: the unread wait is bounded in time instead, by the
     * read's [READ_WAIT_MILLIS], and one still unjudged then is left to the
     * claim. An intent that abandons the attempts answers them as unclaimed:
     * they belong to the flow it ends.
     */
    private val queued = ArrayList<AuthCallback>()
    private var reading = false

    /** Bumped by every user intent; [running] is the value when the running operation was queued. */
    private var intents = 0L
    private var running = 0L

    /** Per server, the provider name for the SSO button; null while unknown. */
    private val ssoNames = mutableMapOf<String, String?>()

    private val savedUrl get() = saved?.let(::normaliseServerUrl)

    /** The saved server a Cancel goes back to; never one this build refuses. */
    private val cancelTarget get() = savedUrl?.takeUnless(::refused)

    init {
        when (entry) {
            LaunchEntry.Start -> start { readSaved() }
            LaunchEntry.SignOut -> start { signOutChecked() }
            // Main may have restored a session while an older browser attempt was live: end it before the picker.
            LaunchEntry.ChangeServer -> {
                abandon()
                start { readSaved(pick = true) }
            }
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
        if (ops.isEmpty()) {
            leaveForm()
            retryAction()
        }
    }

    /**
     * Back to the picker with the last address tried; the saved one and its
     * session stay until another passes. Ends the browser attempts: a late
     * callback can't sign in under the next flow.
     */
    fun changeServer() {
        abandon()
        gate = null
        start(protected = true) { picker(candidate) }
    }

    /** Picker or confirmation Cancel: recheck the saved server, revoking nothing; a refused one leaves only the picker. */
    fun cancelServerChange() {
        cancelTarget?.let { url -> start { check(url) } } ?: changeServer()
    }

    /** P2-12: sign out after all, discarding the offline check-offs. */
    fun confirmSignOut() {
        if (mutableState.value is LaunchState.ConfirmSignOut && ops.isEmpty()) start { signOut() }
    }

    /** P2-12: keep the session and its offline check-offs; startup goes on as on a cold start. */
    fun cancelSignOut() {
        if (mutableState.value is LaunchState.ConfirmSignOut && ops.isEmpty()) start { readSaved() }
    }

    fun confirmServerChange() {
        val confirm = mutableState.value as? LaunchState.ConfirmServerChange ?: return
        val handshake = confirming ?: return
        if (ops.isEmpty()) start { switchTo(confirm.to, handshake) }
    }

    /** The password is never trimmed, stored or logged. */
    fun submitPassword(username: String, password: String) {
        val form = mutableState.value as? LaunchState.SignIn ?: return
        if (form.busy || form.locked || lockMillis(form.baseUrl) > 0 || !form.options.localAuth) return
        mutableState.value = form.copy(problem = null, serverText = null, canRetry = false, busy = true)
        start { signIn(form, username, password) }
    }

    /** The SSO button: ends the previous attempt, stores a new one, then asks the activity to open its login URL. */
    fun startSso() {
        val form = mutableState.value as? LaunchState.SignIn ?: return
        if (form.busy || !form.options.oidc) return
        leaveForm()
        abandon()
        mutableState.value = LaunchState.Browser(form.baseUrl, form.options)
        start { sso(form.baseUrl, form.options) }
    }

    /**
     * The waiting screen's Cancel: every attempt ends now, prepared or not, so
     * no late callback can sign in, and the form returns once the stored
     * record is gone. A failed clear blocks, and Try again repeats it.
     */
    fun cancelSso() {
        val browsing = mutableState.value as? LaunchState.Browser ?: return
        abandon()
        start(protected = true) { endAttempts(browsing.baseUrl, browsing.options) }
    }

    /** No browser could open [failed]. */
    fun browserLaunchFailed(failed: BrowserRequest) {
        enqueue { complete(failed.ticket.server) { oidc.browserLaunchFailed(failed) } }
    }

    /**
     * An Auth Tab result, or the fallback browser left without a callback. A callback whose claim
     * hits a storage error is kept for the block's Try again, like a forwarded one.
     */
    fun browserReturned(outcome: BrowserOutcome) {
        val current = request
        if (current != null) {
            return enqueue {
                val answer = complete(current.ticket.server) { oidc.browserReturned(current, outcome) { onClaimed() } }
                if (answer == Answer.Kept) (outcome as? BrowserOutcome.Callback)?.let { parseAuthCallback(it.uri) }?.let(::keep)
            }
        }
        // After process death the attempt is only on disk: its callback can still finish it.
        (outcome as? BrowserOutcome.Callback)?.let { parseAuthCallback(it.uri) }?.let(::callbackArrived)
    }

    /**
     * A callback AuthRedirectActivity forwarded, judged against the stored
     * attempt's state: at once when that has been read, else after the shared
     * read. One that can't match is answered as unclaimed, so strays never
     * crowd out the valid one, and how many arrived first never matters. The
     * rest wait for the gate, then are answered in order, each after the
     * operation before it.
     */
    fun callbackArrived(callback: AuthCallback) {
        val state = callback.state
        val match = state?.let(sessions::attemptMatches)
        if (state == null || match == false || queued.any { it.state == state }) return handled(false)
        queued += callback
        if (match == null) readAttempt()
        if (gate != null) enqueue { drain() }
    }

    /** The sign-in form's upgrade note: gone for good. */
    fun dismissUpgradeNote() {
        upgradeNote = false
        mutableState.update { (it as? LaunchState.SignIn)?.copy(upgraded = false) ?: it }
        viewModelScope.launch { legacy.clearNote() }
    }

    fun setupOpenFailed() {
        mutableState.update { (it as? LaunchState.SignIn)?.copy(problem = SignInProblem.SetupOpenFailed) ?: it }
    }

    fun playStoreUnavailable() {
        (mutableState.value as? LaunchState.Blocked)?.let { mutableState.value = it.copy(playFailed = true) }
    }

    private fun refused(url: String) = !subPathsSupported && hasServerSubPath(url)

    /**
     * A user intent: cancels every cancellable operation, queued or running,
     * then queues [work]. Cancelling stops at the next suspension, never inside
     * a commit, which runs NonCancellable. [protected] work is not cancelled by
     * a later intent, which waits for it instead.
     */
    private fun start(protected: Boolean = false, work: suspend () -> Unit) {
        intents++
        cancellable.toList().forEach(Job::cancel)
        enqueue(protected, work)
    }

    /** Runs [work] after every operation queued before it, never alongside one. */
    private fun enqueue(protected: Boolean = true, work: suspend () -> Unit) {
        val queuedAt = intents
        val op = viewModelScope.launch(start = CoroutineStart.LAZY) {
            serial.withLock {
                running = queuedAt
                work()
            }
        }
        ops += op
        if (!protected) cancellable += op
        op.invokeOnCompletion {
            ops -= op
            cancellable -= op
        }
        op.start()
    }

    /** Ends every browser attempt in [sessions] at once, and answers the waiting callbacks as unclaimed. */
    private fun abandon() {
        sessions.abandonAttempts()
        // On disk now, not behind the queue: a process that dies before the clear runs still fences it.
        viewModelScope.launch { sessions.storeAbandoned() }
        queued.forEach { _ -> handled(false) }
        queued.clear()
    }

    /**
     * Reads the stored attempt once for every callback waiting on it, then answers those that
     * can't match. Waits [READ_WAIT_MILLIS] at most: the ones still unjudged then stay queued for
     * the claim, which checks them itself, and the next arrival reads again.
     */
    private fun readAttempt() {
        if (reading) return
        reading = true
        viewModelScope.launch {
            withTimeoutOrNull(READ_WAIT_MILLIS) { attempt { sessions.readAttempt() } }
            reading = false
            val unmatched = queued.filter { sessions.attemptMatches(it.state!!) == false }
            queued.removeAll(unmatched)
            unmatched.forEach { _ -> handled(false) }
        }
    }

    private fun block(reason: BlockReason, server: String? = null, retry: () -> Unit) {
        leaveForm()
        retryAction = retry
        mutableState.value = LaunchState.Blocked(reason, server = server)
    }

    /** Before the form goes away: Autofill saves only on the commit after a valid 200, so anything else cancels it. */
    private fun leaveForm() {
        if (mutableState.value is LaunchState.SignIn) autofillEvents.trySend(false)
    }

    /** Runs [work]; on failure blocks on [BlockReason.AuthStorage], whose Try again runs [retry]. */
    private suspend fun <T : Any> storage(retry: suspend () -> Unit, work: suspend () -> T): T? =
        attempt(work).getOrElse {
            block(BlockReason.AuthStorage) { start { retry() } }
            null
        }

    /**
     * The picker, once the attempts [abandon] fenced are gone from disk too. A failed clear blocks
     * with Try again instead: memory keeps the fence, and the sign-out note keeps it across a restart.
     */
    private suspend fun picker(input: String) {
        storage({ picker(input) }) { sessions.clearAbandoned() } ?: return
        leaveForm()
        mutableState.value = LaunchState.Picker(input, canCancel = cancelTarget != null)
    }

    private suspend fun readSaved(pick: Boolean = false) {
        mutableState.value = LaunchState.Reading
        // Main's Change server: the attempts init fenced are cleared before any picker shows.
        if (pick) storage({ readSaved(pick = true) }) { sessions.clearAbandoned() } ?: return
        legacy.runOnce()
        upgradeNote = legacy.notePending()
        val value = attempt { store.read() }.getOrElse { return block(BlockReason.StorageRead) { start { readSaved(pick) } } }
        saved = value
        val url = value?.let(::normaliseServerUrl)
        if (upgradeNote && noteServer == null) noteServer = url
        when {
            value == null -> mutableState.value = LaunchState.Picker()
            // The stored text is never shown: it might hold credentials.
            url == null -> mutableState.value = LaunchState.Picker(invalid = true)
            refused(url) -> mutableState.value = LaunchState.Picker(url, subPath = true)
            pick -> {
                candidate = url
                picker(url)
            }
            else -> check(url)
        }
    }

    private suspend fun check(url: String) {
        candidate = url
        gate = null
        mutableState.value = LaunchState.Checking(url)
        when (val verdict = StartupGate.evaluate(client.fetch(url), versionCode, debug)) {
            is GateVerdict.Blocked -> block(verdict.reason, url) { start { check(url) } }
            is GateVerdict.Compatible -> {
                AppLog.handshake(verdict.handshake)
                if (verdict.skippedMinBuild) AppLog.i(TAG, "Debug build: ignoring the server's minimum Android build")
                onCompatible(url, verdict.handshake)
                commit(url, verdict.handshake)
            }
        }
    }

    private suspend fun commit(url: String, handshake: Handshake) {
        val current = savedUrl
        // An equivalent address is the same server: nothing to confirm or revoke.
        if (current != null && current != url) {
            confirming = handshake
            mutableState.value = LaunchState.ConfirmServerChange(current, url, signOutGuard.unsent())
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
            beforeSignOut()
            sessions.signOut()
        } ?: return
        signOutGuard.discard()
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
        gate = url
        gateOptions = options
        // Cold-start callbacks go first; one that claims nothing leaves the session as it was.
        if (drain()) return
        if (snapshot.session == null) showSignIn(url, options) else verify(url, options, snapshot.generation)
    }

    /**
     * Answers the waiting callbacks in order once the gate is open; true if one routed. A claim
     * that hits a storage error blocks, and keeps that callback and the rest unanswered for the
     * block's Try again, which restores and drains them again: the browser won't send them twice.
     */
    private suspend fun drain(): Boolean {
        val url = gate ?: return false
        val options = gateOptions ?: return false
        val waiting = ArrayDeque(queued)
        queued.clear()
        try {
            while (waiting.isNotEmpty()) {
                val next = waiting.removeFirst()
                when (answer(next, url, options)) {
                    Answer.Ignored -> Unit
                    Answer.Routed -> return true
                    Answer.Kept -> {
                        (listOf(next) + waiting).asReversed().forEach(::keep)
                        waiting.clear()
                        return true
                    }
                }
            }
        } finally {
            // The rest, after one routed: the attempt they could answer is gone.
            waiting.forEach { _ -> handled(false) }
        }
        return false
    }

    /** Puts [callback] back at the front of [queued], still unanswered; a later copy of its state is answered as unclaimed. */
    private fun keep(callback: AuthCallback) {
        queued.filter { it.state == callback.state }.forEach {
            queued.remove(it)
            handled(false)
        }
        queued.add(0, callback)
    }

    private suspend fun sso(url: String, options: AuthOptions) {
        when (val begun = storage({ showSignIn(url, options) }) { oidc.begin(url) } ?: return) {
            is BeginResult.Launch -> {
                request = begun.request
                mutableState.value = LaunchState.Browser(url, options, waiting = true)
                browserEvents.trySend(BrowserEffect.Open(begun.request))
            }
            is BeginResult.Failed -> showSignIn(url, options, ssoProblem = begun.problem)
            // Overtaken: an intent that overtook it routes after this.
            BeginResult.Ignored -> showSignIn(url, options)
        }
    }

    /** The waiting screen's Cancel, after [abandon]: the form returns once the stored record is gone. */
    private suspend fun endAttempts(url: String, options: AuthOptions) {
        storage({ endAttempts(url, options) }) { sessions.clearAbandoned() } ?: return
        showSignIn(url, options)
    }

    /**
     * Answers a forwarded callback, then tells the activity whether it was claimed. A kept one is
     * not answered yet, so the fallback browser's wait reports no cancel over the block.
     */
    private suspend fun answer(callback: AuthCallback, url: String, options: AuthOptions): Answer {
        var claimed = false
        var answer = Answer.Ignored
        try {
            answer = complete(url, options) {
                oidc.completeSignIn(callback) { onClaimed() }.also { claimed = it != SignInCompletion.Ignored }
            }
            return answer
        } finally {
            if (answer != Answer.Kept) handled(claimed)
        }
    }

    private fun handled(claimed: Boolean) {
        browserEvents.trySend(BrowserEffect.Handled(claimed))
    }

    /** A callback claimed the stored attempt: the screen becomes the exchange's, with nothing to cancel. A cancelled operation sends no code. */
    private suspend fun onClaimed(): Boolean {
        if (!currentCoroutineContext().isActive) return false
        leaveForm()
        mutableState.value = LaunchState.Working()
        return true
    }

    /** How [complete] left the callback it answered. */
    private enum class Answer {
        /** Not claimed: the screen stays. */
        Ignored,

        /** It routed. */
        Routed,

        /** Storage failed: blocked, and the callback is kept for Try again, which restores and drains it. */
        Kept,
    }

    /** Runs a completion inside the running operation, which owns the screen. */
    private suspend fun complete(url: String, options: AuthOptions? = gateOptions, work: suspend () -> SignInCompletion): Answer {
        if (options == null) return Answer.Ignored
        val completion = attempt(work).getOrElse {
            block(BlockReason.AuthStorage) { start { restore(url, options) } }
            return Answer.Kept
        }
        return when (completion) {
            SignInCompletion.Ignored -> Answer.Ignored
            is SignInCompletion.Ended -> {
                showSignIn(url, options, ssoProblem = completion.problem)
                Answer.Routed
            }
            // acceptPair has routed.
            is SignInCompletion.Issued -> Answer.Routed
        }
    }

    /** `/me` for the stored session of [generation]. A pair that can't be checked stays, with Try again. */
    private suspend fun verify(url: String, options: AuthOptions, generation: Long) {
        mutableState.value = LaunchState.Working()
        val result = auth.me(url, authorized)
        val now = sessions.state.value
        when {
            // Expired during the check, or signed out or replaced meanwhile.
            now.generation != generation || now.session == null -> showSignIn(url, options)
            result is AuthResult.Ok -> handOff(url)
            else -> showSignIn(url, options, SignInProblem.RestoreFailed) { start { verify(url, options, generation) } }
        }
    }

    private suspend fun signIn(form: LaunchState.SignIn, username: String, password: String) {
        val url = form.baseUrl
        val options = form.options
        val ticket = storage({ showSignIn(url, options) }) { sessions.beginSignIn(url) } ?: return
        val result = auth.login(url, username, password)
        if (result is AuthResult.Ok) {
            autofillEvents.trySend(true)
            return acceptPair(ticket, result.value, options)
        }
        autofillEvents.trySend(false)
        val rejected = result as? AuthResult.Rejected
        when (rejected?.status) {
            401 -> showSignIn(url, options, SignInProblem.InvalidCredentials)
            // Password sign-in is off: Try again rechecks the server's flags.
            400 -> showSignIn(url, options, SignInProblem.SsoOnly) { start { check(url) } }
            409 -> showSignIn(url, options, if (rejected.setupRequired) SignInProblem.SetupRequired else SignInProblem.Failed)
            429 -> showSignIn(url, options, SignInProblem.RateLimited, rejected.serverText, rejected.retryAfterSeconds)
            503 -> showSignIn(url, options, SignInProblem.Unavailable)
            else -> showSignIn(url, options, SignInProblem.Failed)
        }
    }

    /**
     * Checks a newly issued pair with `/me` under its own bearer, then installs
     * it: the one path for every sign-in mode. A retained pair is untouched
     * until the new one is vouched for; a pair that isn't, whose ticket was
     * fenced, or whose operation is cancelled before the commit, is revoked on
     * its own. A commit runs to its end; if the operation was cancelled
     * meanwhile, what cancelled it routes instead.
     */
    private suspend fun acceptPair(ticket: AuthTicket, pair: TokenPair, options: AuthOptions) {
        val url = ticket.server
        if (!sessions.isCurrent(ticket)) {
            withContext(NonCancellable) { auth.logout(url, pair.refreshToken) }
            return showSignIn(url, options, SignInProblem.Failed)
        }
        val checked = try {
            auth.me(url, pairClient(authorized, pair)).also { currentCoroutineContext().ensureActive() }
        } catch (e: CancellationException) {
            withContext(NonCancellable) { auth.logout(url, pair.refreshToken) }
            throw e
        }
        if (checked !is AuthResult.Ok) {
            auth.logout(url, pair.refreshToken)
            return showSignIn(url, options, SignInProblem.Failed)
        }
        val result = attempt { sessions.install(ticket, pair) }
        currentCoroutineContext().ensureActive()
        when (val installed = result.getOrElse { return block(BlockReason.AuthStorage) { start { restore(url, options) } } }) {
            InstallResult.Superseded -> showSignIn(url, options, SignInProblem.Failed)
            is InstallResult.Installed ->
                if (sessions.state.value.generation == installed.snapshot.generation) {
                    handOff(url)
                } else {
                    showSignIn(url, options, SignInProblem.Failed)
                }
        }
    }

    /**
     * Publishes [LaunchState.Ready], after which the activity finishes: only once the callbacks
     * accepted while this operation ran are answered, since one that routes owns the screen, and
     * only if no user intent came after it. A commit that already started still finishes, but a
     * newer intent's operation routes instead.
     */
    private suspend fun handOff(url: String) {
        if (drain() || running != intents) return
        if (upgradeNote) {
            upgradeNote = false
            legacy.clearNote()
        }
        onReady(url)
        if (running != intents) return
        mutableState.value = LaunchState.Ready(url)
    }

    /** Main's Sign out, after sending offline check-offs; asks first when some are left. */
    private suspend fun signOutChecked() {
        mutableState.value = LaunchState.Working(signingOut = true)
        val unsynced = signOutGuard.unsent()
        if (unsynced > 0) mutableState.value = LaunchState.ConfirmSignOut(unsynced) else signOut()
    }

    /** Main's Sign out: ends the session on its server, clears the device even offline, then starts over. */
    private suspend fun signOut() {
        mutableState.value = LaunchState.Working(signingOut = true)
        storage({ signOut() }) {
            sessions.load()
            beforeSignOut()
            sessions.signOut()
        } ?: return
        signOutGuard.discard()
        readSaved()
    }

    private fun showSignIn(
        url: String,
        options: AuthOptions,
        problem: SignInProblem? = null,
        serverText: String? = null,
        lockSeconds: Long? = null,
        ssoProblem: CallbackProblem? = null,
        retry: (() -> Unit)? = null,
    ) {
        retryAction = retry ?: {}
        if (lockSeconds != null) lockedUntil[url] = clock() + lockSeconds * 1000
        val lock = lockMillis(url)
        unlock?.cancel()
        mutableState.value = LaunchState.SignIn(
            url, options, problem, serverText, retry != null, locked = lock > 0, ssoProblem = ssoProblem, ssoName = ssoNames[url],
            upgraded = upgradeNote && url == noteServer,
        )
        if (options.oidc && url !in ssoNames) {
            ssoNames[url] = null
            viewModelScope.launch {
                val name = auth.providerName(url) ?: return@launch
                ssoNames[url] = name
                mutableState.update { (it as? LaunchState.SignIn)?.takeIf { form -> form.baseUrl == url }?.copy(ssoName = name) ?: it }
            }
        }
        if (lock > 0) {
            unlock = viewModelScope.launch {
                delay(lock)
                mutableState.update { (it as? LaunchState.SignIn)?.takeIf { form -> form.baseUrl == url }?.copy(locked = false) ?: it }
            }
        }
    }

    private fun lockMillis(url: String) = (lockedUntil[url] ?: 0) - clock()

    private suspend fun <T> attempt(action: suspend () -> T): Result<T> = try {
        Result.success(action())
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Result.failure(e)
    }

    private companion object {
        const val TAG = "LaunchViewModel"

        /** How long callbacks that arrived before the stored attempt was read wait for that read. */
        const val READ_WAIT_MILLIS = 5_000L
    }
}

/** [base] without the shared session's bearer, guard or refresh: every request carries [pair]'s bearer, and nothing refreshes it. */
private fun pairClient(base: OkHttpClient, pair: TokenPair): OkHttpClient = base.newBuilder()
    .apply {
        interceptors().clear()
        networkInterceptors().clear()
    }
    .authenticator(Authenticator.NONE)
    .addInterceptor { chain ->
        chain.proceed(chain.request().newBuilder().header("Authorization", "Bearer ${pair.accessToken}").build())
    }
    .build()
