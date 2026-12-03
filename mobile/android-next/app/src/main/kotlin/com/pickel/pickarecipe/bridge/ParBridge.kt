package com.pickel.pickarecipe.bridge

import android.util.Log
import android.webkit.WebView
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature

/**
 * `window.ParBridge` over `addWebMessageListener`, allowed for exactly the
 * server's origin and the main frame; never `addJavascriptInterface`.
 */
object ParBridge {
    const val NAME = "ParBridge"
    private const val TAG = "ParBridge"

    /**
     * Components this build implements, set on `<html data-bridge-components>` before any page script.
     * `badges`, `button` and `theme` have no events in the contract yet; listing them would tell a
     * later web feature this build supports events it has never seen.
     */
    val COMPONENTS = listOf("page", "toast")

    /** Both features are required; LaunchActivity's WebView check refuses a WebView without them. */
    fun isSupported(): Boolean =
        WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) &&
            WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)

    fun install(webView: WebView, origin: String, onMessage: (Envelope) -> Unit) {
        val allowed = setOf(origin)
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            WebViewCompat.addWebMessageListener(webView, NAME, allowed) { _, message, sourceOrigin, isMainFrame, _ ->
                val envelope = BridgeCodec.decode(message.data)
                if (envelope == null || !isMainFrame || !Origins.same(origin, sourceOrigin.toString())) {
                    Log.w(TAG, "refused a message: main=$isMainFrame origin=$sourceOrigin valid=${envelope != null}")
                    return@addWebMessageListener
                }
                onMessage(envelope)
            }
        } else {
            Log.e(TAG, "WebView lacks WEB_MESSAGE_LISTENER; the page has no bridge")
        }
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            WebViewCompat.addDocumentStartJavaScript(webView, componentsScript(), allowed)
        } else {
            Log.e(TAG, "WebView lacks DOCUMENT_START_SCRIPT; data-bridge-components is unset")
        }
    }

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
