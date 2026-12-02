// P1-0 navigator spike only; never merged. Wire rules: AGENTS.md and mobile/spike/README.md.
package com.pickarecipe.spike.navigator

import android.util.Log
import android.webkit.WebView
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.net.URI
import org.json.JSONObject

data class Envelope(val id: String, val component: String, val event: String, val data: JSONObject) {
    val isProbe: Boolean get() = id.startsWith("probe-")
}

object Origins {
    /** `scheme://host[:port]` of an http(s) URL, with the default port dropped; null for anything else. */
    fun of(url: String?, allowPath: Boolean = true): String? {
        val uri = runCatching { URI(url?.trim() ?: return null) }.getOrNull() ?: return null
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") return null
        val host = uri.host?.lowercase() ?: return null
        if (uri.rawUserInfo != null) return null
        if (!allowPath && (!(uri.rawPath.isNullOrEmpty() || uri.rawPath == "/") || uri.rawQuery != null || uri.rawFragment != null)) return null
        val port = uri.port
        val defaultPort = if (scheme == "https") 443 else 80
        return if (port == -1 || port == defaultPort) "$scheme://$host" else "$scheme://$host:$port"
    }

    /** A configured origin: nothing after the authority but an optional `/`. */
    fun normalize(raw: String?): String? = of(raw, allowPath = false)

    /** Scheme, host and port exactly. */
    fun same(allowed: String, candidate: String?): Boolean {
        val expected = normalize(allowed) ?: return false
        return normalize(candidate) == expected
    }
}

object BridgeCodec {
    /** The README envelope, `{id, component, event, data: {..., metadata: {url, v}}}`, or null. */
    fun decode(raw: String?): Envelope? {
        val json = runCatching { JSONObject(raw ?: return null) }.getOrNull() ?: return null
        val id = json.opt("id") as? String ?: return null
        val component = json.opt("component") as? String ?: return null
        val event = json.opt("event") as? String ?: return null
        if (id.isEmpty() || component.isEmpty() || event.isEmpty()) return null
        val data = json.opt("data") as? JSONObject ?: return null
        val metadata = data.opt("metadata") as? JSONObject ?: return null
        if (metadata.opt("url") !is String) return null
        val v = metadata.opt("v") as? Number ?: return null
        if (v.toDouble() != v.toInt().toDouble() || v.toInt() < 1) return null
        return Envelope(id, component, event, data)
    }

    fun withMetadata(data: JSONObject, url: String): JSONObject =
        JSONObject(data.toString()).put("metadata", JSONObject().put("url", url).put("v", UserAgent.BRIDGE_LEVEL))

    fun reply(request: Envelope, data: JSONObject, url: String): JSONObject =
        JSONObject().put("id", request.id).put("component", request.component).put("event", request.event).put("data", withMetadata(data, url))

    /** `window.__par.emit(name, object)` for an app event. */
    fun emitScript(event: String, data: JSONObject, url: String): String =
        script("window.__par&&window.__par.emit(${JSONObject.quote(event)},${withMetadata(data, url)})")

    /** `window.__par.receive(object)` with the one reply to a request. */
    fun receiveScript(reply: JSONObject): String = script("window.__par&&window.__par.receive($reply)")

    // JSON is a JS literal except for these two line terminators in older engines.
    private fun script(source: String): String = source.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
}

/**
 * `ParBridge` over WebViewCompat.addWebMessageListener, allowed origin exactly the
 * server, main frame only. Never addJavascriptInterface.
 */
class ParBridge(private val origin: String, private val harness: Harness) {
    fun install(webView: WebView, onMessage: (WebView, Envelope) -> Unit) {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) error("WebView lacks WEB_MESSAGE_LISTENER")
        WebViewCompat.addWebMessageListener(webView, NAME, setOf(origin)) { view, message, sourceOrigin, isMainFrame, _ ->
            val envelope = BridgeCodec.decode(message.data)
            val trusted = isMainFrame && Origins.same(origin, sourceOrigin.toString())
            if (envelope == null || !trusted) {
                if (envelope?.isProbe == true) harness.probe.refused++
                Log.w(TAG, "refused message main=$isMainFrame origin=$sourceOrigin valid=${envelope != null}")
                harness.changed()
                return@addWebMessageListener
            }
            if (envelope.isProbe) {
                if (envelope.id == "probe-main") harness.probe.mainAccepted++ else harness.probe.frameAccepted++
            }
            onMessage(view, envelope)
        }
        // This spike registers no bridge components; say so before any page script runs.
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            WebViewCompat.addDocumentStartJavaScript(webView, COMPONENTS_SCRIPT, setOf(origin))
        } else {
            Log.w(TAG, "WebView lacks DOCUMENT_START_SCRIPT; data-bridge-components is unset")
        }
    }

    companion object {
        const val NAME = "ParBridge"
        private const val TAG = "ParBridge"
        private val COMPONENTS_SCRIPT = """
            (function () {
              if (window.top !== window) return;
              var mark = function () { document.documentElement.setAttribute('data-bridge-components', ''); };
              if (document.documentElement) { mark(); return; }
              new MutationObserver(function (_, observer) {
                if (document.documentElement) { mark(); observer.disconnect(); }
              }).observe(document, { childList: true });
            })();
        """.trimIndent()
    }
}
