// P1-0 navigator spike only; never merged.
package com.pickarecipe.spike.navigator

import android.graphics.Bitmap
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import java.net.URI
import org.json.JSONObject
import org.json.JSONTokener

/**
 * One WebView and its current document. A page outlives its WebView when the
 * renderer dies: [recreate] swaps in a new one at the same URL.
 */
class WebPage(private val nav: NavigatorActivity) {
    var webView: WebView = build()
        private set
    var screen: WebScreen? = null

    /** The committed URL, without par_locale. */
    var url: String = ""
        private set
    val path: String get() = runCatching { URI(url).path }.getOrNull() ?: ""

    private var loadedOnce = false
    private var pageFinished = false
    private var failedThisLoad = false
    var rendered = false
    var docMessageSeen = false
    var overlayOpen = false
    var errorUrl: String? = null
        private set

    var uaJs: String? = null
    var nativeClass: Boolean? = null
    var scroll: JSONObject? = null
    var lastVisit: JSONObject? = null

    /** README: native calls __par only after onPageFinished and the document's first visitRendered. */
    val canEmit: Boolean get() = pageFinished && rendered

    fun load(target: String) {
        url = target
        val first = !loadedOnce
        loadedOnce = true
        webView.loadUrl(if (first) Urls.withLocale(target, nav.launch.locale) else target)
    }

    fun emit(event: String, data: JSONObject): Boolean {
        if (!canEmit) {
            Log.w(TAG, "not ready for $event on $url")
            return false
        }
        webView.evaluateJavascript(BridgeCodec.emitScript(event, data, url), null)
        return true
    }

    fun reply(request: Envelope, data: JSONObject) {
        if (canEmit) webView.evaluateJavascript(BridgeCodec.receiveScript(BridgeCodec.reply(request, data, url)), null)
    }

    /** Reads what the status JSON reports from the page itself. */
    fun read(done: () -> Unit) {
        val view = webView
        view.evaluateJavascript(READ_SCRIPT) { result ->
            if (view !== webView) return@evaluateJavascript
            val json = runCatching { JSONObject(JSONTokener(result).nextValue() as String) }.getOrNull() ?: return@evaluateJavascript
            uaJs = json.optString("ua").ifEmpty { null }
            nativeClass = json.optBoolean("nativeClass")
            scroll = json.optJSONObject("scroll")
            json.optJSONObject("lastVisit")?.let { lastVisit = it }
            done()
        }
    }

    fun retry() {
        val target = errorUrl ?: url
        errorUrl = null
        screen?.hideError()
        webView.loadUrl(target)
        nav.changed()
    }

    fun recreate() {
        detachAndDestroy(webView)
        webView = build()
        loadedOnce = false
        resetDocument()
        screen?.attach(webView)
        load(url)
    }

    fun destroy() {
        detachAndDestroy(webView)
        screen = null
    }

    private fun detachAndDestroy(view: WebView) {
        (view.parent as? ViewGroup)?.removeView(view)
        nav.harness.webviews--
        // Not from inside the dying WebView's own callback.
        Handler(Looper.getMainLooper()).post { view.destroy() }
    }

    private fun resetDocument() {
        pageFinished = false
        failedThisLoad = false
        rendered = false
        docMessageSeen = false
        overlayOpen = false
    }

    private fun build(): WebView = WebView(nav).apply {
        layoutParams = FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.setSupportMultipleWindows(false)
        settings.userAgentString = nav.userAgent
        CookieManager.getInstance().setAcceptCookie(true)
        CookieManager.getInstance().setAcceptThirdPartyCookies(this, false)
        webViewClient = Client()
        nav.bridge.install(this) { view, envelope -> if (view === webView) nav.onMessage(this@WebPage, envelope) }
        nav.harness.webviews++
    }

    private fun committed(raw: String?) {
        if (raw == null || Origins.of(raw) == null) return
        url = Urls.withoutLocale(raw)
        nav.urlChanged(this)
    }

    private inner class Client : WebViewClient() {
        override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
            if (view !== webView) return
            // onReceivedHttpError arrives with the response headers, before this commit; keep that failure.
            val failedBeforeStart = errorUrl != null && errorUrl == url
            resetDocument()
            failedThisLoad = failedBeforeStart
            committed(url)
        }

        override fun onPageFinished(view: WebView, url: String?) {
            if (view !== webView) return
            pageFinished = true
            CookieManager.getInstance().flush()
            if (!failedThisLoad) screen?.hideError()
            nav.pageFinished(this@WebPage)
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String?, isReload: Boolean) {
            if (view === webView) committed(url)
        }

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
            nav.shouldOverride(request)

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (view !== webView || !request.isForMainFrame || Origins.of(request.url.toString()) == null) return
            failed(request, "${error.errorCode} ${error.description}")
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            if (view !== webView || !request.isForMainFrame || response.statusCode < 400) return
            failed(request, "HTTP ${response.statusCode}")
        }

        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            Log.w(TAG, "renderer gone crashed=${detail.didCrash()} url=$url")
            if (view === webView) nav.rendererGone(this@WebPage)
            return true
        }

        private fun failed(request: WebResourceRequest, reason: String) {
            Log.w(TAG, "main frame failed: $reason ${request.url}")
            failedThisLoad = true
            errorUrl = request.url.toString()
            screen?.showError()
            nav.changed()
        }
    }

    private companion object {
        const val TAG = "WebPage"
        val READ_SCRIPT = """
            (function () {
              var s = window.__parSpike, done = [];
              if (s && s.events) done = s.events.filter(function (e) { return e.event === 'visitCompleted'; });
              var root = document.documentElement;
              return JSON.stringify({
                ua: navigator.userAgent,
                nativeClass: !!(root && root.classList.contains('native-app')),
                scroll: s && s.scroll ? s.scroll() : null,
                lastVisit: done.length ? done[done.length - 1].data : null
              });
            })();
        """.trimIndent()
    }
}
