package com.pickel.pickarecipe.auth

import java.net.URI
import java.net.URISyntaxException
import java.net.URLDecoder

/** Must match the server's MOBILE_DEEP_LINK_SCHEMES and the callback intent filter. */
const val AUTH_CALLBACK_URI = "par://auth/callback"

private const val INVALID_REQUEST = "invalid_request"

/** The `par://auth/callback` redirect. */
sealed interface AuthCallback {
    /** The nonce it answers, or null without exactly one: such a callback matches no attempt. */
    val state: String?

    /** A one-time code, worth nothing without the verifier kept on the device. */
    data class Code(val code: String, override val state: String) : AuthCallback {
        override fun toString() = "Code(***)"
    }

    data class Error(val error: String, override val state: String?) : AuthCallback
}

/**
 * What the user is told about a callback error or a browser sign-in that
 * failed. Provider text is never shown. [callbackProblem] never answers
 * [BrowserUnavailable]: only a launch that found no browser does.
 */
enum class CallbackProblem { NotAuthorized, Unavailable, ProviderUnreachable, Incomplete, Cancelled, Failed, BrowserUnavailable }

fun callbackProblem(error: String): CallbackProblem = when (error) {
    "not_authorized" -> CallbackProblem.NotAuthorized
    "server_misconfigured" -> CallbackProblem.Unavailable
    "token_exchange_failed", "temporarily_unavailable" -> CallbackProblem.ProviderUnreachable
    INVALID_REQUEST, "invalid_grant" -> CallbackProblem.Incomplete
    "access_denied" -> CallbackProblem.Cancelled
    else -> CallbackProblem.Failed
}

/**
 * Null unless [uri] is exactly the callback: scheme and authority compared
 * case-insensitively, no userinfo or port, path `/callback`, and every escape
 * valid. Anything in the fragment, which only a server without PKCE would use,
 * is refused. Parameter names are case-sensitive.
 */
fun parseAuthCallback(uri: String): AuthCallback? {
    val parsed = try {
        URI(uri)
    } catch (e: URISyntaxException) {
        return null
    }
    val isCallback = parsed.scheme.equals("par", ignoreCase = true) &&
        parsed.rawAuthority.equals("auth", ignoreCase = true) && parsed.rawPath == "/callback"
    if (!isCallback) return null
    if ('#' in uri) return AuthCallback.Error(INVALID_REQUEST, state = null)

    val params = try {
        parsed.rawQuery.orEmpty().split('&').filter { it.isNotEmpty() }
            .groupBy({ decode(it.substringBefore('=')) }, { decode(it.substringAfter('=', "")) })
    } catch (e: IllegalArgumentException) {
        // java.net.URI already refuses a bad escape on the JVM; this keeps the answer the same where it doesn't.
        return null
    }
    val state = single(params["state"])
    val code = single(params["code"])
    val error = single(params["error"])
    val hasCode = "code" in params
    val hasError = "error" in params
    return when {
        hasError && !hasCode && error != null -> AuthCallback.Error(error, state)
        hasCode && !hasError && code != null && state != null -> AuthCallback.Code(code, state)
        else -> AuthCallback.Error(INVALID_REQUEST, state)
    }
}

private fun decode(text: String): String = URLDecoder.decode(text, "UTF-8")

/** The value when there is exactly one and it isn't empty. */
private fun single(values: List<String>?): String? = values?.singleOrNull()?.takeIf { it.isNotEmpty() }
