package com.pickel.pickarecipe.bridge

import android.webkit.WebView
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebMessageCompat
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.pickel.pickarecipe.bridge.handlers.ChromeHandlers
import com.pickel.pickarecipe.diagnostics.AppLog
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * `window.ParBridge` over `addWebMessageListener`, allowed for exactly the
 * server's origin and the main frame; never `addJavascriptInterface`.
 */
object ParBridge {
    const val NAME = "ParBridge"
    private const val TAG = "ParBridge"

    /**
     * Components this build implements, set on `<html data-bridge-components>` before any page script:
     * the ones the shell answers itself, then every component in the P2-2 handler registry.
     * `badges` and `button` have no events in the contract yet; listing them would tell a
     * later web feature this build supports events it has never seen.
     */
    val COMPONENTS = listOf("page", "toast", "download") + BridgeHandlers(ChromeHandlers.ALL).components

    /** Both features are required; LaunchActivity's WebView check refuses a WebView without them. */
    fun isSupported(): Boolean =
        WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) &&
            WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)

    /** [onMessage] gets the sending frame's own reply proxy with each message. */
    fun install(webView: WebView, origin: String, onMessage: (Envelope, JavaScriptReplyProxy) -> Unit) {
        val allowed = setOf(origin)
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            WebViewCompat.addWebMessageListener(webView, NAME, allowed) { _, message, sourceOrigin, isMainFrame, replyProxy ->
                // getData() throws for an ArrayBuffer, so nothing is read before every check passes.
                if (!accepts(isMainFrame, origin, sourceOrigin.toString(), message.type)) return@addWebMessageListener
                BridgeCodec.decode(message.data)?.let { onMessage(it, replyProxy) }
            }
        } else {
            AppLog.e(TAG, "WebView lacks WEB_MESSAGE_LISTENER; the page has no bridge")
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            WebViewCompat.addDocumentStartJavaScript(webView, componentsScript(), allowed)
            WebViewCompat.addDocumentStartJavaScript(webView, REPLY_SCRIPT, allowed)
        } else {
            AppLog.e(TAG, "WebView lacks DOCUMENT_START_SCRIPT; data-bridge-components is unset")
        }
    }

    /** A string from the main frame of exactly [origin]; anything else is dropped unread. */
    fun accepts(isMainFrame: Boolean, origin: String, sourceOrigin: String, type: Int): Boolean =
        isMainFrame && Origins.same(origin, sourceOrigin) && type == WebMessageCompat.TYPE_STRING

    /**
     * The one reply to [request], posted on the proxy of the frame that sent it: it reaches that
     * document's `window.__par.receive` ([REPLY_SCRIPT]), or nothing if the document is gone, never
     * whatever document is current by then. Replies are advisory to the page: page script can
     * rewrite what it receives, so native never acts on a value the page reports back.
     */
    fun reply(proxy: JavaScriptReplyProxy, request: Envelope, data: JsonObject) {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) return
        runCatching { proxy.postMessage(replyJson(request, data)) }.onFailure { AppLog.w(TAG, "reply dropped", it) }
    }

    /** [BridgeCodec.reply], with the URL the request's own metadata carried. */
    fun replyJson(request: Envelope, data: JsonObject): String {
        val url = ((request.data["metadata"] as? JsonObject)?.get("url") as? JsonPrimitive)?.content.orEmpty()
        return BridgeCodec.reply(request, data, url)
    }

    /** Messages posted on a reply proxy go to `window.__par.receive` in the main frame. */
    val REPLY_SCRIPT = """
        (function () {
          var bridge = window.$NAME;
          if (window.top !== window || !bridge) return;
          bridge.addEventListener('message', function (event) {
            if (window.__par) window.__par.receive(event.data);
          });
        })();
    """.trimIndent()

    private fun componentsScript() = """
        (function () {
          if (window.top !== window) return;
          var mark = function () { document.documentElement.setAttribute('data-bridge-components', '${COMPONENTS.joinToString(" ")}'); };
          if (document.documentElement) { mark(); return; }
          new MutationObserver(function (_, observer) {
            if (document.documentElement) { mark(); observer.disconnect(); }
          }).observe(document, { childList: true });
        })();
    """.trimIndent()
}
