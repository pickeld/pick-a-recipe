package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.nav.AuthExpiredResult
import com.pickel.pickarecipe.nav.FirstLoad
import com.pickel.pickarecipe.nav.MintWait
import com.pickel.pickarecipe.nav.NavIntercept
import com.pickel.pickarecipe.nav.WebSessionGate
import java.io.IOException
import kotlin.coroutines.resume
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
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
 *
 * The 30 s throttle and the last content path belong to one native session:
 * only a mint that produced a code starts the throttle, and another session
 * starts with neither. A recovery waits out a 429's `Retry-After` (up to
 * [RECOVER_MAX_WAIT_MS]) and tells its caller, which can try now or give up.
 */
class WebSessionHandoff(
    private val session: SessionAccess,
    private val clock: () -> Long = System::currentTimeMillis,
    private val sleep: suspend (Long) -> Unit = { delay(it) },
    private val lang: () -> String? = { null }, // P1-9: the app's language for the handoff's `next`
) : WebSessionGate {
    private val lock = Any()
    /** The session key and the last content path it showed. */
    private var lastContent: Pair<String, String>? = null
    private var inFlight: CompletableDeferred<Outcome>? = null
    private var waiters = ArrayList<(MintWait) -> Unit>()
    private var waitNow: Pause? = null

    /** When the last code was minted, and for which session key. */
    private var finishedAt: Long? = null
    private var finishedFor: String? = null
    private var landedFor: String? = null

    /** Completes true when the code minted last for [carriedFor] lands on content, false when it won't. */
    private var carried: CompletableDeferred<Boolean>? = null
    private var carriedFor: String? = null

    /** This native session's key; null when [server] isn't its server or [gen] isn't its generation (null: any). */
    private fun sessionKey(server: String, gen: Long?): String? =
        session.generation.takeIf { server == session.server && (gen == null || gen == it) }?.let { "$server\n$it" }

    /**
     * This gate for one shell, bound to the native session [generation] it
     * started with: once another session replaced it, nothing it asks for
     * mints, carries or lands, and `/login` asks for native sign-in.
     */
    fun bound(generation: Long): WebSessionGate = object : WebSessionGate {
        override suspend fun prepareFirstLoad(server: String, next: String) = prepare(server, next, generation)

        override fun classify(server: String, url: String) = classify(server, url, generation)

        override suspend fun rehandoff(server: String, next: String, waiting: (MintWait) -> Unit) =
            (recover(server, next, generation, waiting) as? Outcome.Minted)?.load

        override suspend fun onAuthExpired(server: String, currentPath: String, waiting: (MintWait) -> Unit) =
            expired(server, currentPath, generation, waiting)

        override fun webSignedIn(server: String) = signedIn(server, generation)

        override fun handoffFinished(server: String, url: String?, ok: Boolean) = finished(server, url, ok, generation)
    }

    override fun webSignedIn(server: String): Boolean = signedIn(server, null)

    private fun signedIn(server: String, gen: Long?): Boolean = synchronized(lock) { sessionKey(server, gen)?.let { it == landedFor } == true }

    override fun handoffFinished(server: String, url: String?, ok: Boolean) = finished(server, url, ok, null)

    private fun finished(server: String, url: String?, ok: Boolean, gen: Long?) {
        val key = sessionKey(server, gen) ?: return
        val landed = ok && url != null && (routeOf(server, url) as? Route.Path)?.path?.let { path ->
            !path.isUnder("/login") && !path.isUnder("/logout") && !path.isUnder("/auth")
        } == true
        val waiting = synchronized(lock) {
            if (landed) landedFor = key
            carried?.takeIf { carriedFor == key }?.also { carried = null }
        }
        waiting?.complete(landed)
    }

    override suspend fun prepareFirstLoad(server: String, next: String): FirstLoad? = prepare(server, next, null)

    private suspend fun prepare(server: String, next: String, gen: Long?): FirstLoad? {
        val target = safeNext(next)
        remember(sessionKey(server, gen), target)
        while (true) {
            val key = sessionKey(server, gen) ?: return null
            val (flight, landing) = synchronized(lock) {
                when {
                    landedFor == key -> return null
                    carriedFor == key && carried != null -> null to carried
                    else -> board(gen, null) to null
                }
            }
            if (landing != null) {
                // Another page carries this session's code: a plain load once it lands, else a mint of our own.
                if (withTimeoutOrNull(LANDING_WAIT_MS) { landing.await() } == true) return null
                synchronized(lock) { if (carried === landing) carried = null }
                continue
            }
            val outcome = fly(flight!!, server, target, gen, FIRST_LOAD_MAX_WAIT_MS)
            if (outcome !is Outcome.Minted) return null
            if (flight.owner) return outcome.load
        }
    }

    /**
     * The web login page never loads: every app WebView is bound to one
     * account's profile, and a web sign-in there would put another account in
     * it. A `/login` answers [NavIntercept.Rehandoff], on which the navigator
     * calls [rehandoff] with its `next` (joining a mint in flight), or
     * [NavIntercept.NeedsSignIn] within 30 s of the last mint or without a
     * native session for [server]. Only `/logout` itself, with or without a
     * query, answers [NavIntercept.SignOut], as Flask routes only that;
     * without a native session anything else proceeds.
     *
     * Paths match as the server routes them. One that hides its route behind an
     * encoded slash or a bad escape signs out if it could reach `/logout`, is
     * refused if it could reach `/login`, and otherwise proceeds without
     * counting as a content path.
     */
    override fun classify(server: String, url: String): NavIntercept = classify(server, url, null)

    private fun classify(server: String, url: String, gen: Long?): NavIntercept {
        val route = routeOf(server, url)
        val path = when (route) {
            Route.Elsewhere -> return NavIntercept.Proceed
            is Route.Unsafe -> route.path
            is Route.Path -> route.path
        }
        val key = sessionKey(server, gen)
        if (path.isUnder("/login")) {
            return synchronized(lock) {
                if (key != null && (inFlight != null || !mintedRecently(key))) NavIntercept.Rehandoff(lastContentPath(key)) else NavIntercept.NeedsSignIn
            }
        }
        if (key == null) return NavIntercept.Proceed
        // The route alone, never its query: a decoded `%3F` or a trailing slash is another path, a 404 on the server.
        if (path == "/logout") return NavIntercept.SignOut
        // Nor are those 404s a page to come back to.
        if (route is Route.Path && !path.isUnder("/logout")) contentPathOf(server, url)?.let { remember(key, it) }
        return NavIntercept.Proceed
    }

    /** As [onAuthExpired]; null unless it has a load. */
    override suspend fun rehandoff(server: String, next: String, waiting: (MintWait) -> Unit): FirstLoad? =
        (recover(server, next, null, waiting) as? Outcome.Minted)?.load

    /**
     * Joins or starts a mint; within 30 s of this session's last code it has
     * no load. [AuthExpiredResult.SignedOut] only when the mint's 401 ended a
     * native session that was still current.
     */
    override suspend fun onAuthExpired(server: String, currentPath: String, waiting: (MintWait) -> Unit): AuthExpiredResult =
        expired(server, currentPath, null, waiting)

    private suspend fun expired(server: String, currentPath: String, gen: Long?, waiting: (MintWait) -> Unit): AuthExpiredResult =
        when (val outcome = recover(server, currentPath, gen, waiting)) {
            is Outcome.Minted -> AuthExpiredResult.Load(outcome.load)
            Outcome.SignedOut -> AuthExpiredResult.SignedOut
            null, Outcome.Failed -> AuthExpiredResult.NeedsSignIn
        }

    private suspend fun recover(server: String, path: String, gen: Long?, waiting: (MintWait) -> Unit): Outcome? {
        val target = safeNext(path)
        val key = sessionKey(server, gen) ?: return null
        remember(key, target)
        val (flight, pause) = synchronized(lock) {
            if (inFlight == null && mintedRecently(key)) return null
            board(gen, waiting) to waitNow
        }
        // Joined a mint that already waits: this caller shows it too.
        if (pause != null && !flight.owner) waiting(pause)
        return fly(flight, server, target, gen, RECOVER_MAX_WAIT_MS)
    }

    /** True when an app link may open in the WebView: same origin, never under `/auth`, and nothing encoded to hide where it goes. */
    fun acceptsAppLink(server: String, url: String): Boolean =
        (routeOf(server, url) as? Route.Path)?.path?.isUnder("/auth") == false

    private fun remember(key: String?, path: String) {
        if (key != null && safeNext(path) == path) synchronized(lock) { lastContent = key to path }
    }

    // Call under [lock].
    private fun lastContentPath(key: String): String = lastContent?.takeIf { it.first == key }?.second ?: "/"

    private sealed interface Outcome {
        data class Minted(val load: FirstLoad) : Outcome

        data object Failed : Outcome

        data object SignedOut : Outcome
    }

    /** [generation]: the native session the code is minted under. */
    private class Flight(val done: CompletableDeferred<Outcome>, val owner: Boolean, val generation: Long)

    // Call under [lock].
    private fun mintedRecently(key: String): Boolean =
        finishedFor == key && finishedAt?.let { clock() - it < REHANDOFF_INTERVAL_MS } == true

    // Call under [lock]. [waiting] hears of every Retry-After pause of this flight.
    private fun board(gen: Long?, waiting: ((MintWait) -> Unit)?): Flight {
        val generation = gen ?: session.generation
        waiting?.let(waiters::add)
        return inFlight?.let { Flight(it, owner = false, generation) } ?: CompletableDeferred<Outcome>().let {
            inFlight = it
            Flight(it, owner = true, generation)
        }
    }

    /** A waiter gets a plain reload of its own [next] once the owner's cookie landed. */
    private suspend fun fly(flight: Flight, server: String, next: String, gen: Long?, maxWaitMs: Long): Outcome {
        if (!flight.owner) {
            val outcome = flight.done.await()
            // Its cookie went to that session's pages only.
            if (outcome is Outcome.Minted && sessionKey(server, gen) == null) return Outcome.Failed
            return if (outcome is Outcome.Minted) Outcome.Minted(FirstLoad(server + next, emptyMap())) else outcome
        }
        var outcome: Outcome = Outcome.Failed
        var finished = false
        try {
            outcome = mint(server, next, flight.generation, maxWaitMs)
            finished = true
        } finally {
            synchronized(lock) {
                inFlight = null
                waiters = ArrayList()
                waitNow = null
                // Only a code counts: a failed mint loaded nothing, so a retry may mint at once.
                if (finished && outcome is Outcome.Minted) {
                    finishedAt = clock()
                    finishedFor = sessionKey(server, flight.generation)
                }
                // The page this code goes to reports its landing; until then nobody else loads plainly.
                if (outcome is Outcome.Minted) {
                    carried?.complete(false)
                    carried = CompletableDeferred()
                    carriedFor = sessionKey(server, flight.generation)
                }
            }
            flight.done.complete(outcome)
        }
        return outcome
    }

    /** A code only for session [generation]: the bearer is whatever session is current when the request goes out. */
    private suspend fun mint(server: String, next: String, generation: Long, maxWaitMs: Long): Outcome {
        var waited = 0L
        while (true) {
            if (session.generation != generation || session.server != server) return Outcome.Failed
            when (val reply = post(server)) {
                is Mint.Code -> {
                    // Another session's bearer may have minted it: never carried into this one's profile.
                    if (session.generation != generation || session.server != server) return Outcome.Failed
                    val url = handoffUrl(server, reply.code, next) ?: return Outcome.Failed
                    return Outcome.Minted(FirstLoad(url, mapOf(HANDOFF_HEADER to "1")))
                }
                is Mint.Busy -> {
                    // Seconds on the wire, clamped just past the budget so the product can't overflow. Past the
                    // budget it fails at once, so the caller can offer a retry.
                    val wait = reply.retryAfterSeconds.coerceIn(1, maxWaitMs / 1000 + 1) * 1000
                    if (waited + wait > maxWaitMs) return Outcome.Failed
                    // A Retry that cut the pause short spends only the time actually waited.
                    waited += pause(wait) ?: return Outcome.Failed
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

    /** Waits [ms], or until a caller tries now; the time spent waiting, or null when a caller gave up. */
    private suspend fun pause(ms: Long): Long? {
        val start = clock()
        val pause = Pause(ms)
        val tell = synchronized(lock) {
            waitNow = pause
            waiters.toList()
        }
        tell.forEach { it(pause) }
        return try {
            coroutineScope {
                var slept = false
                val timer = launch {
                    sleep(ms)
                    slept = true
                    pause.wake.complete(true)
                }
                val wake = pause.wake.await()
                timer.cancel()
                when {
                    !wake -> null
                    slept -> ms
                    else -> (clock() - start).coerceIn(0, ms)
                }
            }
        } finally {
            synchronized(lock) { if (waitNow === pause) waitNow = null }
        }
    }

    private class Pause(override val ms: Long) : MintWait {
        val wake = CompletableDeferred<Boolean>()

        override fun retryNow() {
            wake.complete(true)
        }

        override fun cancel() {
            wake.complete(false)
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
            ?.addQueryParameter("next", withLang(next, lang())) // P1-9
            ?.build()?.toString()

    private sealed interface Mint {
        data class Code(val code: String) : Mint

        data class Busy(val retryAfterSeconds: Long) : Mint

        data object Unauthorized : Mint

        data object Failed : Mint
    }

    companion object {
        const val REHANDOFF_INTERVAL_MS = 30_000L
        /** A first load waits behind the splash, so it gives up sooner. */
        const val FIRST_LOAD_MAX_WAIT_MS = 10_000L

        /** A recovery shows that it waits; a code lives 60 s, so no Retry-After is longer. */
        const val RECOVER_MAX_WAIT_MS = 60_000L
        const val LANDING_WAIT_MS = 20_000L
        private const val HANDOFF_HEADER = "X-PAR-Handoff"
        private const val MAX_BODY_BYTES = 4L * 1024
        private const val MAX_CODE_LENGTH = 512
    }
}
