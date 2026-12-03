package com.pickel.pickarecipe.auth

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import com.pickel.pickarecipe.launch.LaunchActivity

/** The extra that carries a `par://auth/callback` URI to [LaunchActivity]. */
const val EXTRA_AUTH_CALLBACK = "com.pickel.pickarecipe.extra.AUTH_CALLBACK"

/**
 * The Custom Tabs fallback's landing for `par://auth/callback`: translucent
 * and out of history and recents. Forwards only a callback, as an extra on
 * an explicit intent, to the existing [LaunchActivity], then finishes. It
 * reads, claims and stores nothing.
 */
class AuthRedirectActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val uri = intent?.dataString
        if (savedInstanceState == null && uri != null && parseAuthCallback(uri) != null) {
            startActivity(
                Intent(this, LaunchActivity::class.java)
                    .putExtra(EXTRA_AUTH_CALLBACK, uri)
                    .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            )
        }
        finish()
    }
}
