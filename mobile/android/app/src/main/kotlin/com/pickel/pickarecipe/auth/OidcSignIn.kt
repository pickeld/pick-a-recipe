package com.pickel.pickarecipe.auth

import java.security.SecureRandom
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withContext

/** What the browser opens for one attempt. Launch it once: a recreated activity never relaunches it. */
class BrowserRequest internal constructor(val ticket: AuthTicket, val url: String) {
    override fun toString() = "BrowserRequest(server=${ticket.server})"
}

sealed interface BeginResult {
    /** The attempt is stored; open [request] in the browser. */
    data class Launch(val request: BrowserRequest) : BeginResult

    /** Nothing was opened; show [problem] and let the user start again. */
    data class Failed(val problem: CallbackProblem) : BeginResult

    /** A second tap while the first is preparing, or the attempt was overtaken. Change nothing. */
    data object Ignored : BeginResult
}

sealed interface SignInCompletion {
    /**
     * Not this app's attempt, already handled, a claim `onClaimed` refused, or
     * an exchange a newer attempt overtook: the session and any live attempt
     * are unchanged.
     */
    data object Ignored : SignInCompletion

    /** The attempt is over; show [problem]. A retained pair is untouched. */
    data class Ended(val problem: CallbackProblem) : SignInCompletion

    /** A pair was issued and handed to `acceptPair` under [ticket], which has returned. */
    data class Issued(val ticket: AuthTicket) : SignInCompletion
}

/** How the browser came back, from [BrowserSignInLauncher]. */
sealed interface BrowserOutcome {
    data class Callback(val uri: String) : BrowserOutcome {
        override fun toString() = "Callback(***)"
    }

    /** Closed without a callback. A late matching callback can still finish the attempt. */
    data object Cancelled : BrowserOutcome

    /** An Auth Tab result the app didn't expect. */
    data object Failed : BrowserOutcome
}

/**
 * The browser sign-in, PKCE S256 only. It holds no Android objects: the
 * activity opens the browser and reports back, the ViewModel calls these.
 *
 * [acceptPair] is the verify-and-install path password sign-in uses too:
 * `/me` under the new pair first, then `SessionManager.install(ticket, pair)`,
 * revoking only the new pair if `/me` won't vouch for it. Every call throws
 * IOException when the browser attempt can't be stored or cleared.
 *
 * `onClaimed` runs once a callback has claimed the stored attempt, before
 * anything is sent: false refuses the claim, so the code is never exchanged
 * and the completion is [SignInCompletion.Ignored].
 */
class OidcSignIn(
    private val manager: SessionManager,
    private val transport: AuthTransport,
    private val acceptPair: suspend (AuthTicket, TokenPair) -> Unit,
    private val clock: () -> Long = System::currentTimeMillis,
    private val random: SecureRandom = SecureRandom(),
) {
    private val preparing = AtomicBoolean(false)

    /**
     * Starts an attempt at [server], ending the previous one: asks for the
     * login URL with a fresh challenge and stores the attempt before
     * returning anything to open.
     */
    suspend fun begin(server: String): BeginResult {
        if (!preparing.compareAndSet(false, true)) return BeginResult.Ignored
        try {
            val ticket = manager.beginSignIn(server)
            val verifier = generateVerifier(random)
            val login = when (val reply = transport.loginUrl(server, s256Challenge(verifier))) {
                is AuthResult.Ok -> reply.value
                AuthResult.PkceUnsupported -> return BeginResult.Failed(CallbackProblem.Unavailable)
                is AuthResult.Rejected -> return BeginResult.Failed(
                    if (reply.status == 503) CallbackProblem.Unavailable else CallbackProblem.Failed,
                )
                AuthResult.Transport, AuthResult.Malformed -> return BeginResult.Failed(CallbackProblem.Failed)
            }
            if (!isBrowserUrl(login.authUrl) || login.state.isEmpty()) return BeginResult.Failed(CallbackProblem.Failed)
            val record = PendingSignIn(server, login.state, verifier, clock())
            if (!manager.savePendingIfCurrent(ticket, record)) return BeginResult.Ignored
            return BeginResult.Launch(BrowserRequest(ticket, login.authUrl))
        } finally {
            preparing.set(false)
        }
    }

    /** No browser could open [request]: its attempt ends, nothing else does. */
    suspend fun browserLaunchFailed(request: BrowserRequest): SignInCompletion =
        if (manager.abandonSignIn(request.ticket)) {
            SignInCompletion.Ended(CallbackProblem.BrowserUnavailable)
        } else {
            SignInCompletion.Ignored
        }

    /** The user cancelled [request] in the app: a late callback for it can't sign in. */
    suspend fun cancel(request: BrowserRequest): Boolean = manager.abandonSignIn(request.ticket)

    /**
     * The browser opened for [request] came back. A cancel keeps the attempt
     * for a late callback; any outcome for an attempt that was overtaken, by a
     * claimed callback among others, is ignored.
     */
    suspend fun browserReturned(
        request: BrowserRequest,
        outcome: BrowserOutcome,
        onClaimed: suspend (AuthTicket) -> Boolean = { true },
    ): SignInCompletion {
        val completion = (outcome as? BrowserOutcome.Callback)?.let { completeSignIn(it.uri, onClaimed) }
        if (completion != null && completion != SignInCompletion.Ignored) return completion
        if (!manager.isCurrent(request.ticket)) return SignInCompletion.Ignored
        return SignInCompletion.Ended(
            when (outcome) {
                is BrowserOutcome.Callback -> CallbackProblem.Incomplete
                BrowserOutcome.Cancelled -> CallbackProblem.Cancelled
                BrowserOutcome.Failed -> CallbackProblem.Failed
            },
        )
    }

    /**
     * Finishes the attempt a `par://auth/callback` [uri] answers, from either
     * ingress. Only the stored attempt for the selected server, matched by
     * state and still live, is claimed, once; its code and verifier go only to
     * the server that started it. Call after `SessionManager.load()` and
     * `selectServer`, so a cold-start callback finds its record.
     */
    suspend fun completeSignIn(uri: String, onClaimed: suspend (AuthTicket) -> Boolean = { true }): SignInCompletion =
        parseAuthCallback(uri)?.let { completeSignIn(it, onClaimed) } ?: SignInCompletion.Ignored

    /** [completeSignIn] for a callback already parsed: the fields [AuthRedirectActivity] forwards. */
    suspend fun completeSignIn(
        callback: AuthCallback,
        onClaimed: suspend (AuthTicket) -> Boolean = { true },
    ): SignInCompletion {
        val state = callback.state ?: return SignInCompletion.Ignored
        val server = manager.state.value.server ?: return SignInCompletion.Ignored
        val claim = manager.claimCallback(server, state, clock()) ?: return SignInCompletion.Ignored
        if (!onClaimed(claim.ticket)) return SignInCompletion.Ignored
        val code = when (callback) {
            is AuthCallback.Error -> return SignInCompletion.Ended(callbackProblem(callback.error))
            is AuthCallback.Code -> callback.code
        }
        val pending = claim.pending
        // The code is spent once sent: see the answer through, and never leave an issued pair unrevoked.
        val reply = withContext(NonCancellable) { transport.exchange(pending.server, code, pending.verifier) }
        // A newer attempt, sign-out or server change owns the screen now: its failure isn't this one's.
        if (reply !is AuthResult.Ok && !manager.isCurrent(claim.ticket)) return SignInCompletion.Ignored
        return when (reply) {
            is AuthResult.Ok -> {
                if (!currentCoroutineContext().isActive) {
                    withContext(NonCancellable) {
                        if (manager.state.value.server == pending.server) {
                            transport.logout(pending.server, reply.value.refreshToken)
                        }
                    }
                    currentCoroutineContext().ensureActive()
                }
                acceptPair(claim.ticket, reply.value)
                SignInCompletion.Issued(claim.ticket)
            }
            is AuthResult.Rejected -> SignInCompletion.Ended(
                if (reply.status == 503) CallbackProblem.Unavailable else CallbackProblem.Incomplete,
            )
            AuthResult.Transport, AuthResult.Malformed, AuthResult.PkceUnsupported ->
                SignInCompletion.Ended(CallbackProblem.Failed)
        }
    }
}
