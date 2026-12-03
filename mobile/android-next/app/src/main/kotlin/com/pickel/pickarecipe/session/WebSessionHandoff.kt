package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.nav.FirstLoad
import com.pickel.pickarecipe.nav.NavIntercept
import com.pickel.pickarecipe.nav.WebSessionGate
import java.io.IOException
import kotlin.coroutines.resume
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
 */
class WebSessionHandoff(
    private val session: SessionAccess,
    private val clock: () -> Long = System::currentTimeMillis,
    private val sleep: suspend (Long) -> Unit = { delay(it) },
) : WebSessionGate {
    private val lock = Any()
    private var lastRehandoffAt: Long? = null
    private var lastContentPath = "/"

    override suspend fun prepareFirstLoad(server: String, next: String): FirstLoad? {
        val target = safeNext(next)
        remember(target)
        return mint(server, target)
    }

    /**
     * On [NavIntercept.Rehandoff] the navigator calls [prepareFirstLoad] with its
     * `next`; this call has already counted it against the 30 s limit. A second
     * `/login` within 30 s answers [NavIntercept.SignOut]. Without a native
     * session for [server] everything proceeds, and the web signs in itself.
     */
    override fun classify(server: String, url: String): NavIntercept {
        val path = contentPathOf(server, url) ?: return NavIntercept.Proceed
        return when {
            session.server != server -> NavIntercept.Proceed
            path.isUnder("/login") ->
                if (claimRehandoff()) NavIntercept.Rehandoff(synchronized(lock) { lastContentPath }) else NavIntercept.SignOut
            path.isUnder("/logout") -> NavIntercept.SignOut
            else -> {
                remember(path)
                NavIntercept.Proceed
            }
        }
    }

    /** Signs out natively, and returns null, when the last re-handoff was under 30 s ago. */
    override suspend fun onAuthExpired(server: String, currentPath: String): FirstLoad? {
        val target = safeNext(currentPath)
        remember(target)
        if (session.server != server) return null
        if (!claimRehandoff()) {
            session.signOut()
            return null
        }
        return mint(server, target)
    }

    /** True when an app link may open in the WebView: same origin, and never under `/auth`. */
    fun acceptsAppLink(server: String, url: String): Boolean =
        contentPathOf(server, url)?.isUnder("/auth") == false

    private fun remember(path: String) {
        if (safeNext(path) == path) synchronized(lock) { lastContentPath = path }
    }

    private fun claimRehandoff(): Boolean = synchronized(lock) {
        val now = clock()
        val last = lastRehandoffAt
        if (last != null && now - last < REHANDOFF_INTERVAL_MS) return false
        lastRehandoffAt = now
        true
    }

    private suspend fun mint(server: String, next: String): FirstLoad? {
        if (session.server != server) return null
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
