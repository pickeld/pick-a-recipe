package com.pickel.pickarecipe.nav.feel

import android.webkit.WebSettings
import android.webkit.WebViewClient

/** Why a screen shows the native error view instead of its document. */
enum class FailureKind { NETWORK, HTTP, SSL, RENDERER }

/** One failed main-frame load; [code] is what Details shows next to the URL. */
data class LoadFailure(val kind: FailureKind, val code: String, val url: String)

/**
 * Which WebView errors replace the page with the native error view. Only the
 * main frame counts: a broken image or API call is the web app's to handle.
 */
object LoadErrorPolicy {
    /** onReceivedError. */
    fun network(mainFrame: Boolean, errorCode: Int, description: String?, url: String): LoadFailure? {
        if (!mainFrame) return null
        // A link the shell already handed elsewhere, or a load a newer one replaced.
        if (errorCode == WebViewClient.ERROR_UNSUPPORTED_SCHEME) return null
        if (errorCode == WebViewClient.ERROR_UNKNOWN && description?.contains("ERR_ABORTED") == true) return null
        val code = listOfNotNull("net $errorCode", description?.takeIf { it.isNotBlank() }).joinToString(" ")
        return LoadFailure(FailureKind.NETWORK, code, url)
    }

    /** onReceivedHttpError: a 4xx is the SPA's own not-found or sign-in page, a 5xx means the server is down. */
    fun http(mainFrame: Boolean, status: Int, url: String): LoadFailure? =
        if (mainFrame && status >= 500) LoadFailure(FailureKind.HTTP, "HTTP $status", url) else null

    /**
     * onReceivedSslError, after the load was cancelled. The callback has no
     * frame, so any request to the server's own origin counts: its certificate
     * is the main frame's too. Another origin's broken certificate only loses
     * that resource.
     */
    fun ssl(sameOrigin: Boolean, primaryError: Int, url: String): LoadFailure? =
        if (sameOrigin) LoadFailure(FailureKind.SSL, "SSL $primaryError", url) else null

    fun renderer(url: String) = LoadFailure(FailureKind.RENDERER, "renderer gone", url)

    /** P2-11: offline, a screen's start URL comes from the HTTP cache when it has one. */
    fun startCacheMode(offline: Boolean): Int =
        if (offline) WebSettings.LOAD_CACHE_ELSE_NETWORK else WebSettings.LOAD_DEFAULT
}

/**
 * Renderer deaths. One renderer serves every WebView, so a single death
 * calls back once per WebView within moments: those count as one incident.
 * Past [limit] incidents in [windowMs] the pages stop reloading on their own
 * and show the error view, so a page that kills its renderer cannot loop.
 */
class RendererRecovery(
    private val now: () -> Long,
    private val limit: Int = 3,
    private val windowMs: Long = 60_000,
    private val burstMs: Long = 2_000,
) {
    enum class Action { RECREATE, SHOW_ERROR, REFILL_STANDBY, DROP_STANDBY }

    private val incidents = ArrayDeque<Long>()

    fun onGone(standby: Boolean): Action {
        val time = now()
        while (incidents.isNotEmpty() && time - incidents.first() >= windowMs) incidents.removeFirst()
        val last = incidents.lastOrNull()
        if (last == null || time - last > burstMs) incidents.addLast(time)
        val looping = incidents.size > limit
        return when {
            standby -> if (looping) Action.DROP_STANDBY else Action.REFILL_STANDBY
            else -> if (looping) Action.SHOW_ERROR else Action.RECREATE
        }
    }
}
