package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.nav.AuthExpiredResult
import com.pickel.pickarecipe.nav.FirstLoad
import com.pickel.pickarecipe.nav.NavIntercept
import com.pickel.pickarecipe.nav.WebSessionGate
import java.io.IOException
import kotlin.coroutines.resume
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

/**
 * Signs the WebView in with a code from `POST /api/mobile/web-session`
 * (AGENTS.md, "WebView session").
 *
 * `X-PAR-Handoff` goes only on a [FirstLoad] built from a code this class just
 * minted; [classify] has no way to return headers, so a link to someone else's
 * code loads without it and the server refuses it.
 *
 * One mint runs at a time. Every retained WebView shares the cookie store and
 * reports `auth.expired` on its own, so a caller that arrives while a mint is in
 * flight waits for it and gets a plain reload of its own path, or the same
 * failure. Signing out deletes the account's WebView profile, the Shopping offline queue with it, so
 * this class never does it on a guess: only a `/logout` load, or a 401 from the
 * mint while the native session is still current, signs out. A 401 behind a
 * refused refresh finds the session already ended as an expiry, which keeps the
 * profile for the account's next sign-in.
 *
 * The first handoff of a native session (server and generation) counts only
 * once a page reports it landed on content ([handoffFinished]). Until then
 * every [prepareFirstLoad] waits for the page carrying the code, and mints
 * again if that page fails, parks, lands on `/login` or never reports.
 */
class WebSessionHandoff(
    private val session: SessionAccess,
    private val clock: () -> Long = System::currentTimeMillis,
    private val sleep: suspend (Long) -> Unit = { delay(it) },
) : WebSessionGate {
    private val lock = Any()
    private var lastContentPath = "/"
    private var inFlight: CompletableDeferred<Outcome>? = null
    private var finishedAt: Long? = null
    private var landedFor: String? = null

    /** Completes true when the code minted last for [carriedFor] lands on content, false when it won't. */
    private var carried: CompletableDeferred<Boolean>? = null
    private var carriedFor: String? = null

    private fun sessionKey(server: String): String? = server.takeIf { it == session.server }?.let { "$it\n${session.generation}" }

    override fun webSignedIn(server: String): Boolean = synchronized(lock) { sessionKey(server)?.let { it == landedFor } == true }

    override fun handoffFinished(server: String, url: String?, ok: Boolean) {
        val key = sessionKey(server) ?: return
        val landed = ok && url != null && (routeOf(server, url) as? Route.Path)?.path?.let { path ->
            !path.isUnder("/login") && !path.isUnder("/logout") && !path.isUnder("/auth")
        } == true
        val waiting = synchronized(lock) {
            if (landed) landedFor = key
            carried?.takeIf { carriedFor == key }?.also { carried = null }
        }
        waiting?.complete(landed)
    }

    override suspend fun prepareFirstLoad(server: String, next: String): FirstLoad? {
        val target = safeNext(next)
        remember(target)
        while (true) {
            val key = sessionKey(server) ?: return null
            val (flight, landing) = synchronized(lock) {
                when {
                    landedFor == key -> return null
                    carriedFor == key && carried != null -> null to carried
                    else -> board() to null
                }
            }
            if (landing != null) {
                // Another page carries this session's code: a plain load once it lands, else a mint of our own.
                if (withTimeoutOrNull(LANDING_WAIT_MS) { landing.await() } == true) return null
                synchronized(lock) { if (carried === landing) carried = null }
                continue
            }
            val outcome = fly(flight!!, server, target)
            if (outcome !is Outcome.Minted) return null
            if (flight.owner) return outcome.load
        }
    }

    /**
     * A `/login` answers [NavIntercept.Rehandoff], on which the navigator calls
     * [rehandoff] with its `next`, unless a mint is in flight or finished
     * within 30 s; then it proceeds and the web login page shows. Only `/logout`
     * answers [NavIntercept.SignOut]. Without a native session for [server]
     * everything proceeds, and the web signs in itself.
     *
     * Paths match as the server routes them. One that hides its route behind an
     * encoded slash or a bad escape signs out if it could reach `/logout`, and
     * otherwise proceeds without counting as a content path.
     */
    override fun classify(server: String, url: String): NavIntercept {
        if (session.server != server) return NavIntercept.Proceed
        val path = when (val route = routeOf(server, url)) {
            Route.Elsewhere -> return NavIntercept.Proceed
            is Route.Unsafe -> return if (route.path.isUnder("/logout")) NavIntercept.SignOut else NavIntercept.Proceed
            is Route.Path -> route.path
        }
        return when {
            path.isUnder("/login") -> synchronized(lock) {
                if (inFlight == null && !mintedRecently()) NavIntercept.Rehandoff(lastContentPath) else NavIntercept.Proceed
            }
            path.isUnder("/logout") -> NavIntercept.SignOut
            else -> {
                contentPathOf(server, url)?.let(::remember)
                NavIntercept.Proceed
            }
        }
    }

    /** As [onAuthExpired]; null unless it has a load. */
    override suspend fun rehandoff(server: String, next: String): FirstLoad? =
        (recover(server, next) as? Outcome.Minted)?.load

    /**
     * Joins or starts a mint; within 30 s of the last one finishing it needs
     * sign-in. [AuthExpiredResult.SignedOut] only when the mint's 401 ended a
     * native session that was still current.
     */
    override suspend fun onAuthExpired(server: String, currentPath: String): AuthExpiredResult =
        when (val outcome = recover(server, currentPath)) {
            is Outcome.Minted -> AuthExpiredResult.Load(outcome.load)
            Outcome.SignedOut -> AuthExpiredResult.SignedOut
            null, Outcome.Failed -> AuthExpiredResult.NeedsSignIn
        }

    private suspend fun recover(server: String, path: String): Outcome? {
        val target = safeNext(path)
        remember(target)
        if (session.server != server) return null
        val flight = synchronized(lock) { if (inFlight == null && mintedRecently()) null else board() } ?: return null
        return fly(flight, server, target)
    }

    /** True when an app link may open in the WebView: same origin, never under `/auth`, and nothing encoded to hide where it goes. */
    fun acceptsAppLink(server: String, url: String): Boolean =
        (routeOf(server, url) as? Route.Path)?.path?.isUnder("/auth") == false

    private fun remember(path: String) {
        if (safeNext(path) == path) synchronized(lock) { lastContentPath = path }
    }

    private sealed interface Outcome {
        data class Minted(val load: FirstLoad) : Outcome

        data object Failed : Outcome

        data object SignedOut : Outcome
    }

    private class Flight(val done: CompletableDeferred<Outcome>, val owner: Boolean)

    // Call under [lock].
    private fun mintedRecently(): Boolean = finishedAt?.let { clock() - it < REHANDOFF_INTERVAL_MS } == true

    // Call under [lock].
    private fun board(): Flight =
        inFlight?.let { Flight(it, owner = false) } ?: CompletableDeferred<Outcome>().let {
            inFlight = it
            Flight(it, owner = true)
        }

    /** A waiter gets a plain reload of its own [next] once the owner's cookie landed. */
    private suspend fun fly(flight: Flight, server: String, next: String): Outcome {
        if (!flight.owner) {
            val outcome = flight.done.await()
            return if (outcome is Outcome.Minted) Outcome.Minted(FirstLoad(server + next, emptyMap())) else outcome
        }
        var outcome: Outcome = Outcome.Failed
        var finished = false
        try {
            outcome = mint(server, next)
            finished = true
        } finally {
            synchronized(lock) {
                inFlight = null
                if (finished) finishedAt = clock()
                // The page this code goes to reports its landing; until then nobody else loads plainly.
                if (outcome is Outcome.Minted) {
                    carried?.complete(false)
                    carried = CompletableDeferred()
                    carriedFor = sessionKey(server)
                }
            }
            flight.done.complete(outcome)
        }
        return outcome
    }

    private suspend fun mint(server: String, next: String): Outcome {
        var waited = 0L
        while (true) {
            val generation = session.generation
            when (val reply = post(server)) {
                is Mint.Code -> {
                    val url = handoffUrl(server, reply.code, next) ?: return Outcome.Failed
                    return Outcome.Minted(FirstLoad(url, mapOf(HANDOFF_HEADER to "1")))
                }
                is Mint.Busy -> {
                    val wait = reply.retryAfterSeconds.coerceIn(1, MAX_WAIT_MS) * 1000
                    if (waited + wait > MAX_WAIT_MS) return Outcome.Failed
                    sleep(wait)
                    waited += wait
                }
                Mint.Unauthorized -> {
                    // The authenticator's refused refresh ended the session (an expiry, not ours to wipe).
                    if (session.generation != generation || session.server != server) return Outcome.Failed
                    session.signOut()
                    return Outcome.SignedOut
                }
                Mint.Failed -> return Outcome.Failed
            }
        }
    }

    private suspend fun post(server: String): Mint {
        val url = "$server/api/mobile/web-session".toHttpUrlOrNull() ?: return Mint.Failed
        val client = session.authorizedClient().newBuilder().followRedirects(false).followSslRedirects(false).build()
        val call = client.newCall(
            Request.Builder().url(url).header("Accept", "application/json").post(ByteArray(0).toRequestBody()).build(),
        )
        return suspendCancellableCoroutine { continuation ->
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(
                object : Callback {
                    override fun onFailure(call: Call, e: IOException) = continuation.resume(Mint.Failed)

                    override fun onResponse(call: Call, response: Response) {
                        val result = try {
                            response.use(::read)
                        } catch (e: IOException) {
                            Mint.Failed
                        }
                        continuation.resume(result)
                    }
                },
            )
        }
    }

    private fun read(response: Response): Mint = when (response.code) {
        200 -> {
            val source = response.body.source()
            if (source.request(MAX_BODY_BYTES + 1)) {
                Mint.Failed
            } else {
                val code = runCatching {
                    ((Json.parseToJsonElement(source.buffer.readUtf8()) as? JsonObject)?.get("code") as? JsonPrimitive)
                        ?.takeIf { it.isString }?.content
                }.getOrNull()
                if (code.isNullOrBlank() || code.length > MAX_CODE_LENGTH) Mint.Failed else Mint.Code(code)
            }
        }
        429 -> Mint.Busy(response.header("Retry-After")?.trim()?.toLongOrNull() ?: 1)
        401 -> Mint.Unauthorized
        else -> Mint.Failed
    }

    private fun handoffUrl(server: String, code: String, next: String): String? =
        "$server/auth/app-session".toHttpUrlOrNull()?.newBuilder()
            ?.addQueryParameter("code", code)
            ?.addQueryParameter("next", next)
            ?.build()?.toString()

    private sealed interface Mint {
        data class Code(val code: String) : Mint

        data class Busy(val retryAfterSeconds: Long) : Mint

        data object Unauthorized : Mint

        data object Failed : Mint
    }

    companion object {
        const val REHANDOFF_INTERVAL_MS = 30_000L
        const val MAX_WAIT_MS = 10_000L
        const val LANDING_WAIT_MS = 20_000L
        private const val HANDOFF_HEADER = "X-PAR-Handoff"
        private const val MAX_BODY_BYTES = 4L * 1024
        private const val MAX_CODE_LENGTH = 512
    }
}
