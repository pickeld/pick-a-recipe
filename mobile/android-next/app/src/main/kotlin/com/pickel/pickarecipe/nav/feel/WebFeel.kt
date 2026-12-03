package com.pickel.pickarecipe.nav.feel

import android.app.Activity
import android.view.View
import android.webkit.WebView
import android.webkit.WebView.HitTestResult
import androidx.core.content.ContextCompat
import com.pickel.pickarecipe.R
import kotlin.math.roundToInt

/** Appearance and touch for every app WebView, so it feels like a native screen. */
object WebFeel {
    const val MIN_TEXT_ZOOM = 50
    const val MAX_TEXT_ZOOM = 200

    /** The theme background behind the page, so nothing flashes white before first paint. */
    fun container(view: View) {
        view.setBackgroundColor(ContextCompat.getColor(view.context, R.color.background))
    }

    fun install(webView: WebView) {
        container(webView)
        webView.settings.textZoom = textZoomFor(webView.resources.configuration.fontScale)
        webView.setOnLongClickListener { view ->
            val consume = consumesLongPress((view as WebView).hitTestResult.type)
            if (consume) {
                // performLongClick vibrates when the listener handles it; a swallowed press stays silent.
                view.isHapticFeedbackEnabled = false
                view.post { view.isHapticFeedbackEnabled = true }
            }
            consume
        }
    }

    /** Hands the launch from LaunchActivity to MainActivity without a window animation. */
    @Suppress("DEPRECATION") // overrideActivityTransition (API 34) would have to run in the opened activity.
    fun noTransition(activity: Activity) = activity.overridePendingTransition(0, 0)

    /** The system font scale as WebView text zoom: 1.3 is 130. */
    fun textZoomFor(fontScale: Float): Int {
        if (fontScale.isNaN() || fontScale <= 0f) return 100
        return (fontScale * 100).roundToInt().coerceIn(MIN_TEXT_ZOOM, MAX_TEXT_ZOOM)
    }

    /**
     * Links and images would open WebView's context menu, link preview or drag
     * shadow, which no native screen has. Text (phone numbers, addresses and
     * fields included) keeps long-press for selection.
     */
    @Suppress("DEPRECATION") // ANCHOR_TYPE still comes back from older WebViews.
    fun consumesLongPress(hitType: Int): Boolean = when (hitType) {
        HitTestResult.ANCHOR_TYPE,
        HitTestResult.IMAGE_TYPE,
        HitTestResult.IMAGE_ANCHOR_TYPE,
        HitTestResult.SRC_ANCHOR_TYPE,
        HitTestResult.SRC_IMAGE_ANCHOR_TYPE,
        -> true
        else -> false
    }
}
