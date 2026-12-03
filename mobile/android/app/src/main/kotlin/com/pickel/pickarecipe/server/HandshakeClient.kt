package com.pickel.pickarecipe.server

import java.io.IOException
import java.security.cert.CertificateException
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

sealed interface HandshakeResponse {
    data class Body(val text: String) : HandshakeResponse

    data object NotFound : HandshakeResponse

    data object TooLarge : HandshakeResponse

    /** Transport failure, redirect or a status other than 2xx and 404. */
    data class Failed(val tls: Boolean) : HandshakeResponse
}

/**
 * Asks a server whether this build can work with it. No cookies, credentials,
 * cache or redirects: a redirect could move to another origin or drop HTTPS.
 */
class HandshakeClient(
    private val userAgent: String,
    private val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .callTimeout(10, TimeUnit.SECONDS)
        .followRedirects(false)
        .followSslRedirects(false)
        .build(),
) {
    suspend fun fetch(baseUrl: String): HandshakeResponse {
        // Appended, not resolved, so a subpath such as /recipes is kept.
        val url = "$baseUrl/api/app/handshake".toHttpUrlOrNull() ?: return HandshakeResponse.Failed(tls = false)
        val call = client.newCall(Request.Builder().url(url).header("User-Agent", userAgent).build())
        return suspendCancellableCoroutine { continuation ->
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(
                object : Callback {
                    override fun onFailure(call: Call, e: IOException) {
                        continuation.resume(HandshakeResponse.Failed(tls = isTlsFailure(e)))
                    }

                    override fun onResponse(call: Call, response: Response) {
                        val result = try {
                            response.use(::classify)
                        } catch (e: IOException) {
                            HandshakeResponse.Failed(tls = isTlsFailure(e))
                        }
                        continuation.resume(result)
                    }
                },
            )
        }
    }

    private fun classify(response: Response): HandshakeResponse {
        if (response.code == 404) return HandshakeResponse.NotFound
        if (!response.isSuccessful) return HandshakeResponse.Failed(tls = false)
        val source = response.body.source()
        if (source.request(MAX_BODY_BYTES + 1)) return HandshakeResponse.TooLarge
        return HandshakeResponse.Body(source.buffer.readUtf8())
    }

    companion object {
        const val MAX_BODY_BYTES = 64L * 1024
    }
}

internal fun isTlsFailure(error: Throwable): Boolean =
    generateSequence(error) { it.cause }.any { it is SSLException || it is CertificateException }
