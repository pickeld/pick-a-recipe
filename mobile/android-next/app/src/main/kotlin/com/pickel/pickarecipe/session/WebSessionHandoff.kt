package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.nav.FirstLoad
import com.pickel.pickarecipe.nav.NavIntercept
import com.pickel.pickarecipe.nav.WebSessionGate
import java.io.IOException
import kotlin.coroutines.resume
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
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
 * flight waits for it and gets a plain reload of its own path. Signing out wipes
 * web storage, the Shopping offline queue included, so it happens only when a
 * page loaded after a successful handoff still reports expiry within 30 s.
 */
class WebSessionHandoff(
    private val session: SessionAccess,
    private val clock: () -> Long = System::currentTimeMillis,
    private val sleep: suspend (Long) -> Unit = { delay(it) },
) : WebSessionGate {
    private val lock = Any()
    private var lastContentPath = "/"
    private var inFlight: CompletableDeferred<Unit>? = null
    private var finishedAt: Long? = null
    private var landed = false
    private val reloaded = mutableSetOf<String>()

    override suspend fun prepareFirstLoad(server: String, next: String): FirstLoad? {
        val target = safeNext(next)
        remember(target)
        if (session.server != server) return null
        return fly(synchronized(lock) { board() }, server, target)
    }

    /**
     * On [NavIntercept.Rehandoff] the navigator calls [prepareFirstLoad] with its
     * `next`, which joins a mint already in flight. A `/login` within 30 s of the
     * last mint finishing answers [NavIntercept.SignOut]. Without a native
     * session for [server] everything proceeds, and the web signs in itself.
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
                val last = finishedAt
                if (inFlight == null && last != null && clock() - last < REHANDOFF_INTERVAL_MS) {
                    NavIntercept.SignOut
                } else {
                    NavIntercept.Rehandoff(lastContentPath)
                }
            }
            path.isUnder("/logout") -> NavIntercept.SignOut
            else -> {
                contentPathOf(server, url)?.let(::remember)
                NavIntercept.Proceed
            }
        }
    }

    override suspend fun onAuthExpired(server: String, currentPath: String): FirstLoad? =
        onAuthExpired(server, currentPath, pageLoadedAt = null)

    /**
     * [pageLoadedAt] is when the reporting page started loading, on [clock].
     * Within 30 s of a mint finishing: a page loaded before it gets a plain
     * reload, one loaded after it signs out, and after a failed mint the answer
     * is null with neither. A null [pageLoadedAt] counts as loaded before the
     * mint once per path, so each page gets one reload before it can sign out.
     */
    suspend fun onAuthExpired(server: String, currentPath: String, pageLoadedAt: Long?): FirstLoad? {
        val target = safeNext(currentPath)
        remember(target)
        if (session.server != server) return null
        val flight = synchronized(lock) {
            val last = finishedAt
            when {
                inFlight != null || last == null || clock() - last >= REHANDOFF_INTERVAL_MS -> board()
                !landed -> return null
                pageLoadedAt?.let { it < last } ?: reloaded.add(target) -> return reload(server, target)
                else -> null
            }
        }
        if (flight == null) {
            session.signOut()
            return null
        }
        return fly(flight, server, target)
    }

    /** True when an app link may open in the WebView: same origin, never under `/auth`, and nothing encoded to hide where it goes. */
    fun acceptsAppLink(server: String, url: String): Boolean =
        (routeOf(server, url) as? Route.Path)?.path?.isUnder("/auth") == false

    private fun remember(path: String) {
        if (safeNext(path) == path) synchronized(lock) { lastContentPath = path }
    }

    private class Flight(val done: CompletableDeferred<Unit>, val owner: Boolean)

    // Call under [lock].
    private fun board(): Flight =
        inFlight?.let { Flight(it, owner = false) } ?: CompletableDeferred<Unit>().let {
            inFlight = it
            Flight(it, owner = true)
        }

    private suspend fun fly(flight: Flight, server: String, next: String): FirstLoad? {
        if (!flight.owner) {
            flight.done.await()
            return reload(server, next)
        }
        var load: FirstLoad? = null
        var finished = false
        try {
            load = mint(server, next)
            finished = true
        } finally {
            synchronized(lock) {
                inFlight = null
                if (finished) {
                    finishedAt = clock()
                    landed = load != null
                    reloaded.clear()
                }
            }
            flight.done.complete(Unit)
        }
        return load
    }

    private fun reload(server: String, path: String) = FirstLoad(server + path, emptyMap())

    private suspend fun mint(server: String, next: String): FirstLoad? {
        var waited = 0L
        while (true) {
            when (val reply = post(server)) {
                is Mint.Code -> return FirstLoad(handoffUrl(server, reply.code, next) ?: return null, mapOf(HANDOFF_HEADER to "1"))
                is Mint.Busy -> {
                    val wait = reply.retryAfterSeconds.coerceIn(1, MAX_WAIT_MS) * 1000
                    if (waited + wait > MAX_WAIT_MS) return null
                    sleep(wait)
                    waited += wait
                }
                Mint.Unauthorized -> {
                    session.signOut()
                    return null
                }
                Mint.Failed -> return null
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
        private const val HANDOFF_HEADER = "X-PAR-Handoff"
        private const val MAX_BODY_BYTES = 4L * 1024
        private const val MAX_CODE_LENGTH = 512
    }
}
