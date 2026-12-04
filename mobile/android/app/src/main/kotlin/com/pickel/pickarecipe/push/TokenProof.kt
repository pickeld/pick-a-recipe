package com.pickel.pickarecipe.push

import com.pickel.pickarecipe.diagnostics.AppLog
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull

/** The relay's answer to `POST /register/challenge` (push-relay/README.md, "Token ownership proof"). */
sealed interface ChallengeAnswer {
    /** 202: the nonce is on its way in an FCM data message. */
    data object Sent : ChallengeAnswer

    /** 404: a relay older than the proof contract. */
    data object NotSupported : ChallengeAnswer

    /** 410 `token_unregistered`: FCM says this token is dead. */
    data object TokenUnregistered : ChallengeAnswer

    /** 429: not before [seconds]. */
    data class RateLimited(val seconds: Long) : ChallengeAnswer

    /** 502 or 503 (or any 5xx a proxy answers): try again later. */
    data object Unavailable : ChallengeAnswer

    /** 400, 413 or anything the contract does not name: a bug in the request; retrying won't help. */
    data object Refused : ChallengeAnswer

    companion object {
        private const val DEFAULT_RETRY_SECONDS = 60L

        fun of(status: Int, retryAfter: String?): ChallengeAnswer = when (status) {
            202 -> Sent
            404 -> NotSupported
            410 -> TokenUnregistered
            429 -> RateLimited(retryAfter?.trim()?.takeIf { it.length in 1..6 && it.all(Char::isDigit) }?.toLong() ?: DEFAULT_RETRY_SECONDS)
            in 500..599 -> Unavailable
            else -> Refused
        }
    }
}

/** What the registration does next. */
sealed interface ProofStep {
    data object AwaitChallenge : ProofStep

    data object RegisterWithoutProof : ProofStep

    data object RenewToken : ProofStep

    data object Rechallenge : ProofStep

    data class Pause(val millis: Long) : ProofStep

    data class Fail(val code: String) : ProofStep
}

/**
 * The decisions of one relay registration. Every retry happens at most once, and at most
 * [MAX_CHALLENGES] challenges go out in all: the relay allows a device 6 an hour (burst 3).
 */
class ProofAttempt {
    private var challenges = 0
    private var renewed = false
    private var paused = false
    private var rechallenged = false

    /** Before each `POST /register/challenge`; false once the budget is spent. */
    fun spend(): Boolean {
        if (challenges >= MAX_CHALLENGES) return false
        challenges++
        return true
    }

    fun afterChallenge(answer: ChallengeAnswer): ProofStep = when (answer) {
        ChallengeAnswer.Sent -> ProofStep.AwaitChallenge
        ChallengeAnswer.NotSupported -> ProofStep.RegisterWithoutProof
        ChallengeAnswer.TokenUnregistered -> if (renewed) ProofStep.Fail(PushFailure.FAILED) else ProofStep.RenewToken.also { renewed = true }
        is ChallengeAnswer.RateLimited ->
            if (paused || answer.seconds > MAX_PAUSE_SECONDS) ProofStep.Fail(PushFailure.NETWORK) else ProofStep.Pause(answer.seconds * 1000).also { paused = true }
        ChallengeAnswer.Unavailable -> ProofStep.Fail(PushFailure.NETWORK)
        ChallengeAnswer.Refused -> ProofStep.Fail(PushFailure.FAILED)
    }

    /**
     * After `/register` refused with [code]: null keeps the refusal as it is (as before proofs).
     * A wrong or expired proof asks for one new challenge; `proof_required` means the relay
     * wants a proof this registration could not send, which the web shows as `failed`.
     */
    fun afterRegister(code: String, proofSent: Boolean): ProofStep? = when (code) {
        INVALID_PROOF, PROOF_EXPIRED ->
            if (proofSent && !rechallenged) ProofStep.Rechallenge.also { rechallenged = true } else ProofStep.Fail(PushFailure.FAILED)
        PROOF_REQUIRED -> ProofStep.Fail(PushFailure.FAILED)
        else -> null
    }

    companion object {
        const val MAX_CHALLENGES = 3

        /** Longer waits fail as `network`: the bridge gives `push.enable` 2 minutes in all. */
        const val MAX_PAUSE_SECONDS = 20L
        const val INVALID_PROOF = "invalid_proof"
        const val PROOF_EXPIRED = "proof_expired"
        const val PROOF_REQUIRED = "proof_required"
    }
}

/**
 * The one registration waiting for its challenge nonce. [PushFirebaseService] offers every
 * `data.c` it gets; with nothing armed, or a value that is not a nonce, the offer is dropped.
 */
class ChallengeWaiter(private val timeoutMillis: Long = TIMEOUT_MILLIS) {
    private var armed: CompletableDeferred<String>? = null

    inner class Armed internal constructor(private val nonce: CompletableDeferred<String>) {
        /** The nonce, or null after [timeoutMillis] (Doze can hold the message). */
        suspend fun await(): String? = withTimeoutOrNull(timeoutMillis) { nonce.await() }

        fun close() {
            synchronized(this@ChallengeWaiter) { if (armed === nonce) armed = null }
            nonce.cancel()
        }
    }

    /** Arms before the challenge is requested, so a nonce that beats the 202 still lands. */
    fun arm(): Armed {
        val nonce = CompletableDeferred<String>()
        synchronized(this) {
            armed?.cancel()
            armed = nonce
        }
        return Armed(nonce)
    }

    /** True when a registration was waiting and [value] is a nonce; the first one wins. */
    fun offer(value: String): Boolean {
        if (!isNonce(value)) return false
        val nonce = synchronized(this) { armed.also { armed = null } } ?: return false
        return nonce.complete(value)
    }

    companion object {
        const val TIMEOUT_MILLIS = 60_000L
        private val NONCE = Regex("[A-Za-z0-9_-]{1,128}")

        fun isNonce(value: String): Boolean = NONCE.matches(value)
    }
}

/** The relay's endpoint, and the FCM token it was sealed for (a renewed one after a 410). */
data class RelayEndpoint(val endpoint: String, val token: String)

/**
 * PAR-059: registers an FCM token with the relay, proving this app instance owns it. A relay
 * without `/register/challenge` gets the old registration without a proof. Neither the token
 * nor the nonce is ever logged. The whole flow ends within [deadlineMillis], pauses, nonce
 * waits and relay calls together, so `push.enable` (and a `push.disable` queued behind it)
 * answers inside the bridge's 2 minutes.
 */
class TokenProofFlow(
    private val relay: RelayApi,
    private val fcm: FcmTokens,
    private val challenges: ChallengeWaiter,
    private val pause: suspend (Long) -> Unit = { delay(it) },
    private val deadlineMillis: Long = DEADLINE_MILLIS,
) {
    suspend fun register(origin: String, token: String?, vapidKey: String, appId: String): RelayEndpoint =
        withTimeoutOrNull(deadlineMillis) { attempt(origin, token, vapidKey, appId) } ?: run {
            AppLog.i(TAG, "the relay registration took over ${deadlineMillis / 1000} s")
            throw PushFailure(PushFailure.NETWORK)
        }

    private suspend fun attempt(origin: String, token: String?, vapidKey: String, appId: String): RelayEndpoint {
        var current = token ?: fcm.token()
        val attempt = ProofAttempt()
        while (true) {
            if (!attempt.spend()) throw PushFailure(PushFailure.NETWORK)
            val armed = challenges.arm()
            val step = try {
                when (val first = attempt.afterChallenge(relay.challenge(origin, current, vapidKey, appId))) {
                    ProofStep.AwaitChallenge -> {
                        val nonce = armed.await() ?: run {
                            AppLog.i(TAG, "no relay challenge within ${ChallengeWaiter.TIMEOUT_MILLIS / 1000} s")
                            throw PushFailure(PushFailure.NETWORK)
                        }
                        register(origin, current, vapidKey, appId, nonce, attempt)?.let { return RelayEndpoint(it, current) } ?: ProofStep.Rechallenge
                    }
                    ProofStep.RegisterWithoutProof -> {
                        AppLog.i(TAG, "the relay has no challenge endpoint: registering without a proof")
                        return RelayEndpoint(register(origin, current, vapidKey, appId, null, attempt)!!, current)
                    }
                    else -> first
                }
            } finally {
                armed.close()
            }
            when (step) {
                ProofStep.RenewToken -> {
                    AppLog.i(TAG, "the relay says the FCM token is dead: renewing it")
                    current = fcm.renew()
                }
                is ProofStep.Pause -> pause(step.millis)
                is ProofStep.Fail -> throw PushFailure(step.code)
                else -> AppLog.i(TAG, "the relay refused the proof: asking for a new challenge")
            }
        }
    }

    /** The endpoint, or null for one more challenge; any other refusal throws. */
    private suspend fun register(origin: String, token: String, vapidKey: String, appId: String, proof: String?, attempt: ProofAttempt): String? = try {
        relay.register(origin, token, vapidKey, appId, proof)
    } catch (e: PushFailure) {
        when (val step = attempt.afterRegister(e.code, proofSent = proof != null)) {
            null -> throw e
            ProofStep.Rechallenge -> null
            is ProofStep.Fail -> throw PushFailure(step.code).also { AppLog.w(TAG, "the relay refused the registration: ${e.code}") }
            else -> throw e
        }
    }

    companion object {
        private const val TAG = "PushProof"

        /** Leaves `push.enable` time for the server calls around the proof within its 2 minutes. */
        const val DEADLINE_MILLIS = 90_000L
    }
}
