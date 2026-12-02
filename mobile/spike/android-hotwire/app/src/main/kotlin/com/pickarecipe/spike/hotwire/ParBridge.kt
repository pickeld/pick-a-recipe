// P1-0 navigator spike only; never merged. Bridge wire rules: AGENTS.md and mobile/spike/README.md.
package com.pickarecipe.spike.hotwire

import android.util.Log
import android.webkit.WebView
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature

/**
 * Our own `par` channel, one per WebView, separate from Hotwire's
 * TurboSessionChannel. It registers no Hotwire bridge components and never
 * translates between the two envelopes.
 */
class ParBridge(private val webView: WebView, private val originRule: String, private val sink: Sink) {
    interface Sink {
        fun onParMessage(bridge: ParBridge, envelope: ParProtocol.Envelope, firstOfDocument: Boolean)
        fun onParProbe(accepted: Boolean, mainFrame: Boolean)
        fun onParRejected(reason: String)
    }

    var installed = false
        private set
    var documentStartScript = false
        private set

    private var pageFinished = false
    private var renderedSinceLoad = false
    private var documentSeen = false

    /** The web overlay as this document last reported it. */
    var overlayOpen = false
        private set

    /** Must run before the WebView's first load. */
    fun install() {
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            // Only the allowed origin gets window.ParBridge at all; receive() still
            // checks the frame and the exact origin of every message.
            WebViewCompat.addWebMessageListener(webView, NAME, setOf(originRule)) { _, message, sourceOrigin, isMainFrame, _ ->
                receive(message.data, sourceOrigin.toString(), isMainFrame)
            }
            installed = true
        } else {
            Log.e(TAG, "WEB_MESSAGE_LISTENER unsupported; no par channel (no addJavascriptInterface fallback)")
            return
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            WebViewCompat.addDocumentStartJavaScript(webView, NO_COMPONENTS_SCRIPT, setOf(originRule))
            documentStartScript = true
        } else {
            Log.w(TAG, "DOCUMENT_START_SCRIPT unsupported; data-bridge-components is not set")
        }
    }

    fun receive(data: String?, sourceOrigin: String, isMainFrame: Boolean) {
        val decoded = ParProtocol.decode(data)
        val probe = decoded.id?.startsWith(ParProtocol.PROBE_PREFIX) == true
        if (!ParProtocol.isTrustedSource(sourceOrigin, originRule, isMainFrame)) {
            Log.w(TAG, "refused message from $sourceOrigin mainFrame=$isMainFrame")
            if (probe) sink.onParProbe(accepted = false, mainFrame = isMainFrame) else sink.onParRejected("source")
            return
        }
        if (probe) {
            sink.onParProbe(accepted = true, mainFrame = true)
            return
        }
        when (decoded) {
            is ParProtocol.Decoded.Rejected -> {
                Log.w(TAG, "rejected message: ${decoded.reason}")
                sink.onParRejected(decoded.reason)
            }
            is ParProtocol.Decoded.Ok -> {
                val envelope = decoded.envelope
                val first = !documentSeen
                documentSeen = true
                when (envelope.event) {
                    "visitRendered" -> renderedSinceLoad = true
                    "overlayState" -> envelope.open?.let { overlayOpen = it }
                }
                sink.onParMessage(this, envelope, first)
            }
        }
    }

    /** A new document is loading in this WebView: Hotwire's cold-boot onPageStarted. */
    fun onPageStarted() {
        pageFinished = false
        renderedSinceLoad = false
        documentSeen = false
        overlayOpen = false
    }

    /** Hotwire's cold-boot onPageFinished, which runs after the WebView's own. */
    fun onPageFinished() {
        pageFinished = true
    }

    /** Native may call `__par` only after the page finished and the document's first visitRendered. */
    val canEmit get() = installed && pageFinished && renderedSinceLoad

    fun emit(event: String): Boolean {
        if (!canEmit) return false
        webView.evaluateJavascript(ParProtocol.emitScript(event, webView.url.orEmpty()), null)
        return true
    }

    companion object {
        const val NAME = "ParBridge"
        private const val TAG = "PAR_BRIDGE"

        // This spike registers no components; document.documentElement can be
        // missing this early, so wait for it.
        private const val NO_COMPONENTS_SCRIPT = """(function () {
  var set = function () { document.documentElement.setAttribute('data-bridge-components', '') }
  if (document.documentElement) { set(); return }
  new MutationObserver(function (_, observer) {
    if (document.documentElement) { set(); observer.disconnect() }
  }).observe(document, { childList: true })
})()"""
    }
}
