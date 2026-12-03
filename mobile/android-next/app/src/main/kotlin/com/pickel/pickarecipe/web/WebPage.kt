package com.pickel.pickarecipe.web

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import com.pickel.pickarecipe.bridge.BridgeCodec
import com.pickel.pickarecipe.bridge.Envelope
import com.pickel.pickarecipe.bridge.Origins
import com.pickel.pickarecipe.bridge.ParBridge
import kotlinx.serialization.json.JsonObject

interface PageHost {
    /** The canonical server URL from LaunchActivity, without a trailing slash. */
    val server: String
    val userAgent: String
    fun onMessage(page: WebPage, envelope: Envelope)

    /** shouldOverrideUrlLoading for a main-frame navigation; true cancels it. */
    fun intercept(page: WebPage, request: WebResourceRequest): Boolean
    fun onUrlChanged(page: WebPage)
    fun onRendererGone(page: WebPage)
}

/**
 * One document in one WebView, inside [view] so a renderer crash can swap
 * the WebView without the screen noticing.
 */
class WebPage(private val context: Context, private val host: PageHost) {
    val view = FrameLayout(context)
    val origin: String = Origins.of(host.server) ?: error("server has no origin")

    /** The committed URL. */
    var url: String = ""
        private set
    var title: String? = null
    var overlayOpen = false
        private set

    private var pageFinished = false
    private var started = false
    private var rendered = false
    private var shown = false
    private var restoreScroll: Int? = null
    private var webView = build()

    /** The path and query under the server, for routing. */
    val path: String get() = pathUnder(host.server, url)

    /**
     * Unsolicited emits wait for onPageFinished and the first visitRendered.
     * A hidden document never paints, so for it the gate is the first
     * visitStarted, which `main.tsx` can only post once `__par` is installed.
     */
    val canEmit: Boolean get() = pageFinished && (rendered || (started && !shown))

    val scrollY: Int get() = webView.scrollY

    fun load(target: String, headers: Map<String, String> = emptyMap(), scroll: Int? = null) {
        url = target
        restoreScroll = scroll?.takeIf { it > 0 }
        webView.loadUrl(target, headers)
    }

    fun emit(event: String, data: JsonObject = JsonObject(emptyMap())): Boolean {
        if (!canEmit) return false
        webView.evaluateJavascript(BridgeCodec.emitScript(event, data, url), null)
        return true
    }

    /** Replies go out as soon as the request arrives. */
    fun reply(request: Envelope, data: JsonObject) {
        webView.evaluateJavascript(BridgeCodec.receiveScript(BridgeCodec.reply(request, data, url)), null)
    }

    /** Every WebView not on screen reports `visibilityState` hidden. */
    fun setShown(value: Boolean) {
        if (shown == value) return
        shown = value
        if (value) webView.onResume() else webView.onPause()
    }

    fun recreate() {
        discard(webView)
        webView = build()
        load(url)
    }

    fun destroy() = discard(webView)

    private fun discard(old: WebView) {
        resetDocument()
        view.removeView(old)
        // Never from inside the dying WebView's own callback.
        Handler(Looper.getMainLooper()).post { old.destroy() }
    }

    private fun resetDocument() {
        pageFinished = false
        started = false
        rendered = false
        overlayOpen = false
    }

    private fun handle(envelope: Envelope) {
        if (envelope.component == BridgeCodec.APP) {
            when (envelope.event) {
                "visitStarted" -> started = true
                "visitRendered" -> {
                    rendered = true
                    restoreScroll?.let { y -> webView.post { webView.scrollTo(0, y) } }
                    restoreScroll = null
                }
                "overlayState" -> overlayOpen = envelope.data["open"]?.toString() == "true"
            }
        }
        host.onMessage(this, envelope)
    }

    @SuppressLint("SetJavaScriptEnabled") // The web app is the UI; only the server's own origin gets the bridge.
    private fun build(): WebView = WebView(context).apply {
        layoutParams = FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.setSupportMultipleWindows(false)
        settings.userAgentString = host.userAgent
        CookieManager.getInstance().setAcceptCookie(true)
        CookieManager.getInstance().setAcceptThirdPartyCookies(this, false)
        webViewClient = Client()
        val self = this
        ParBridge.install(this, origin) { envelope -> if (webView === self) handle(envelope) }
        if (!shown) onPause()
        view.addView(this, 0)
    }

    private inner class Client : WebViewClient() {
        override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
            if (view !== webView) return
            resetDocument()
            committed(url)
        }

        override fun onPageFinished(view: WebView, url: String?) {
            if (view !== webView) return
            pageFinished = true
            CookieManager.getInstance().flush()
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String?, isReload: Boolean) {
            if (view === webView) committed(url)
        }

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
            request.isForMainFrame && host.intercept(this@WebPage, request)

        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            Log.w(TAG, "renderer gone, crashed=${detail.didCrash()}")
            if (view === webView) host.onRendererGone(this@WebPage)
            return true
        }

        private fun committed(raw: String?) {
            if (raw == null || !Origins.same(origin, raw)) return
            url = raw
            host.onUrlChanged(this@WebPage)
        }
    }

    private companion object {
        const val TAG = "WebPage"
    }
}

/** The path, query and nothing else of a same-origin [url], relative to a [server] that may have a subpath. */
fun pathUnder(server: String, url: String): String {
    val rest = if (url.startsWith(server) && url.getOrNull(server.length) in listOf(null, '/', '?', '#')) {
        url.substring(server.length)
    } else {
        url.substringAfter("://").let { s -> s.indexOf('/').let { if (it < 0) "" else s.substring(it) } }
    }
    val path = rest.substringBefore('#')
    return if (path.startsWith("/")) path else "/$path"
}
