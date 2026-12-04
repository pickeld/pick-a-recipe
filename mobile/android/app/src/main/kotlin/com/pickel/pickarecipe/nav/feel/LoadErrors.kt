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

    /**
     * onReceivedHttpError: a 4xx is the SPA's own not-found or sign-in page, a 5xx means the server is down.
     * [offline]: no request reached the server, so a 5xx is a stale cached answer (offline loads prefer
     * the cache) and the reason the user hears is the connection, not the server.
     */
    fun http(mainFrame: Boolean, status: Int, url: String, offline: Boolean = false): LoadFailure? =
        if (mainFrame && status >= 500) LoadFailure(if (offline) FailureKind.NETWORK else FailureKind.HTTP, "HTTP $status", url) else null

    /**
     * onReceivedSslError, after the load was cancelled. The callback has no
     * frame, so any request to the server's own origin counts: its certificate
     * is the main frame's too. Another origin's broken certificate only loses
     * that resource.
     */
    fun ssl(sameOrigin: Boolean, primaryError: Int, url: String): LoadFailure? =
        if (sameOrigin) LoadFailure(FailureKind.SSL, "SSL $primaryError", url) else null

    fun renderer(url: String) = LoadFailure(FailureKind.RENDERER, "renderer gone", url)

    /** P3-1: offline, the document loaded (from the cache) but its screen never rendered, as a lazy chunk that can't load. */
    fun unrendered(url: String) = LoadFailure(FailureKind.NETWORK, "not rendered offline", url)

    /** P2-11: offline, a screen's start URL comes from the HTTP cache when it has one. */
    fun startCacheMode(offline: Boolean): Int =
        if (offline) WebSettings.LOAD_CACHE_ELSE_NETWORK else WebSettings.LOAD_DEFAULT
}

/**
 * Renderer deaths of one screen's WebView. Each death of the current WebView
 * generation counts once: the dead view is detached before its replacement
 * exists, so a late callback from it never reaches the budget. Up to [limit]
 * deaths in [windowMs] rebuild the WebView; past that the screen shows the
 * native error view and allocates nothing until the user taps Retry, so a
 * page that kills its renderer on every load cannot loop.
 */
class RendererBudget(
    private val now: () -> Long,
    private val limit: Int = 2,
    private val windowMs: Long = 60_000,
) {
    private val deaths = ArrayDeque<Long>()

    /**
     * Set by the death that spends the budget and kept, however much time
     * passes, until [reset]: a parked screen waits for Retry.
     */
    var parked = false
        private set

    /** Records one death; true when the WebView may be rebuilt and reloaded. */
    fun onDeath(): Boolean {
        deaths.addLast(now())
        return allowed.also { if (!it) parked = true }
    }

    /** False while the last [windowMs] hold more than [limit] deaths. */
    val allowed: Boolean
        get() {
            val time = now()
            while (deaths.isNotEmpty() && time - deaths.first() >= windowMs) deaths.removeFirst()
            return deaths.size <= limit
        }

    /** The user tapped Retry: a fresh budget. */
    fun reset() {
        deaths.clear()
        parked = false
    }
}

/**
 * One [RendererBudget] per screen, held by the activity rather than the
 * screen's page: unloading a hidden screen destroys its page, and the page
 * built when it comes back must still be parked.
 */
class RendererBudgets<K>(private val now: () -> Long) {
    private val budgets = HashMap<K, RendererBudget>()

    fun of(key: K): RendererBudget = budgets.getOrPut(key) { RendererBudget(now) }

    /** The screen left its stack for good. */
    fun removed(key: K) {
        budgets.remove(key)
    }
}
