package com.pickel.pickarecipe.auth

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import com.pickel.pickarecipe.launch.LaunchActivity

/** The extras that carry a callback's parsed fields to [LaunchActivity]. */
const val EXTRA_AUTH_CODE = "com.pickel.pickarecipe.extra.AUTH_CODE"
const val EXTRA_AUTH_STATE = "com.pickel.pickarecipe.extra.AUTH_STATE"
const val EXTRA_AUTH_ERROR = "com.pickel.pickarecipe.extra.AUTH_ERROR"
internal val CALLBACK_EXTRAS = listOf(EXTRA_AUTH_CODE, EXTRA_AUTH_STATE, EXTRA_AUTH_ERROR)

/**
 * The callback [uri] answers, if it may be forwarded: null for anything but
 * the callback, and for any URI with a fragment, where a server without PKCE
 * would put tokens.
 */
fun forwardableCallback(uri: String): AuthCallback? = if ('#' in uri) null else parseAuthCallback(uri)

/** Only the parsed code, state and error: never the URI. */
internal fun AuthCallback.extras(): Map<String, String> = when (this) {
    is AuthCallback.Code -> mapOf(EXTRA_AUTH_CODE to code, EXTRA_AUTH_STATE to state)
    is AuthCallback.Error -> listOfNotNull(EXTRA_AUTH_ERROR to error, state?.let { EXTRA_AUTH_STATE to it }).toMap()
}

/** The callback [extras] carries, as [AuthCallback.extras] wrote it, or null. */
internal fun callbackFromExtras(extras: (String) -> String?): AuthCallback? {
    val code = extras(EXTRA_AUTH_CODE)
    val state = extras(EXTRA_AUTH_STATE)
    val error = extras(EXTRA_AUTH_ERROR)
    return when {
        code != null && error == null && state != null -> AuthCallback.Code(code, state)
        error != null && code == null -> AuthCallback.Error(error, state)
        else -> null
    }
}

/**
 * The Custom Tabs fallback's landing for `par://auth/callback`: translucent
 * and out of history and recents. Forwards only a callback's parsed fields,
 * as extras on an explicit intent, to the existing [LaunchActivity], then
 * finishes. It reads, claims and stores nothing.
 */
class AuthRedirectActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val callback = intent?.dataString?.let(::forwardableCallback)
        if (savedInstanceState == null && callback != null) {
            val forward = Intent(this, LaunchActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            callback.extras().forEach { (key, value) -> forward.putExtra(key, value) }
            startActivity(forward)
        }
        finish()
    }
}
