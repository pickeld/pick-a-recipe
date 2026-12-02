// P1-0 navigator spike only; never merged. Contract: mobile/spike/README.md.
package com.pickarecipe.spike.hotwire

import java.net.URI
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull

/** The `par` wire, with no Android types, so the JVM tests cover it. */
object ParProtocol {
    const val BRIDGE_LEVEL = 1
    const val COMPONENT = "app"
    const val PROBE_PREFIX = "probe-"

    /** P0-11a's root events the web posts (contracts/bridge-contract.json). */
    val WEB_EVENTS = setOf("visitProposed", "visitStarted", "visitRendered", "visitCompleted", "overlayState", "refreshDone")
    val NATIVE_EVENTS = setOf("navigate", "back", "refresh")

    private val NEVER_IN_WEBVIEW = listOf("/api", "/auth", "/logout", "/socket.io")
    private val BUILD = Regex("^[0-9]+(\\.[0-9]+)*$")

    data class Envelope(val id: String, val event: String, val data: JsonObject, val url: String, val v: Int) {
        val path: String? get() = (data["path"] as? JsonPrimitive)?.takeIf { it.isString }?.content
        val open: Boolean? get() = (data["open"] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull
    }

    sealed interface Decoded {
        val id: String?

        data class Ok(val envelope: Envelope) : Decoded {
            override val id get() = envelope.id
        }

        data class Rejected(val reason: String, override val id: String?) : Decoded
    }

    fun decode(raw: String?): Decoded {
        val root = raw?.let { runCatching { Json.parseToJsonElement(it) }.getOrNull() } as? JsonObject
            ?: return Decoded.Rejected("not-json-object", null)
        val id = root.string("id")?.takeIf { it.isNotEmpty() } ?: return Decoded.Rejected("id", null)
        if (root.string("component") != COMPONENT) return Decoded.Rejected("component", id)
        val event = root.string("event")?.takeIf { it in WEB_EVENTS } ?: return Decoded.Rejected("event", id)
        val data = root["data"] as? JsonObject ?: return Decoded.Rejected("data", id)
        val metadata = data["metadata"] as? JsonObject ?: return Decoded.Rejected("metadata", id)
        val url = metadata.string("url") ?: return Decoded.Rejected("metadata.url", id)
        val v = (metadata["v"] as? JsonPrimitive)?.takeIf { !it.isString }?.intOrNull ?: return Decoded.Rejected("metadata.v", id)
        return Decoded.Ok(Envelope(id, event, data, url, v))
    }

    /** A JS statement for `evaluateJavascript` that emits a native app event. */
    fun emitScript(event: String, pageUrl: String, data: Map<String, JsonElement> = emptyMap()): String {
        require(event in NATIVE_EVENTS) { "not a native event: $event" }
        val metadata = JsonObject(mapOf("url" to JsonPrimitive(pageUrl), "v" to JsonPrimitive(BRIDGE_LEVEL)))
        val payload = JsonObject(data - "metadata" + ("metadata" to metadata))
        return "window.__par&&window.__par.emit(${JsonPrimitive(event)},$payload);"
    }

    /** The stock UA first, then ` PickARecipeApp/<build> (android; bridge N)`. */
    fun userAgent(stock: String, build: String): String {
        require(BUILD.matches(build)) { "build must be dotted digits: $build" }
        return "${stock.trim()} PickARecipeApp/$build (android; bridge $BRIDGE_LEVEL)"
    }

    /** `scheme://host:port` with an explicit port, or null for anything but a bare http(s) origin or URL. */
    fun originOf(location: String): String? {
        val uri = runCatching { URI(location.trim()) }.getOrNull() ?: return null
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") return null
        if (uri.rawUserInfo != null) return null
        val host = uri.host?.lowercase()?.takeIf { it.isNotEmpty() } ?: return null
        val port = if (uri.port == -1) (if (scheme == "https") 443 else 80) else uri.port
        return "$scheme://$host:$port"
    }

    /** True only for the main frame of exactly the allowed origin: scheme, host and port. */
    fun isTrustedSource(sourceOrigin: String?, allowedOrigin: String, isMainFrame: Boolean): Boolean {
        if (!isMainFrame || sourceOrigin == null) return false
        val source = originOf(sourceOrigin) ?: return false
        if (sourceOrigin.trimEnd('/').count { it == '/' } > 2) return false
        return source == originOf(allowedOrigin)
    }

    /** The allowed-origin rule `addWebMessageListener` takes: no default port, no trailing slash. */
    fun originRule(server: String): String? {
        val uri = runCatching { URI(server.trim()) }.getOrNull() ?: return null
        originOf(server) ?: return null
        if (!uri.rawPath.isNullOrEmpty() && uri.rawPath != "/") return null
        if (uri.rawQuery != null || uri.rawFragment != null) return null
        val scheme = uri.scheme.lowercase()
        val port = if (uri.port == -1) "" else ":${uri.port}"
        return "$scheme://${uri.host.lowercase()}$port"
    }

    fun pathOf(location: String): String =
        runCatching { URI(location.trim()).rawPath }.getOrNull()?.ifEmpty { "/" } ?: ""

    fun isNeverInWebView(path: String): Boolean =
        NEVER_IN_WEBVIEW.any { path == it || path.startsWith("$it/") }

    /** Appends `par_locale` to the first URL a WebView loads; the web strips it. */
    fun withLocale(location: String, locale: String): String =
        location + (if ('?' in location) "&" else "?") + "par_locale=$locale"

    private fun JsonObject.string(key: String): String? =
        (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
}
