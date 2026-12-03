package com.pickel.pickarecipe.bridge

import com.pickel.pickarecipe.server.APP_BRIDGE_LEVEL
import com.pickel.pickarecipe.server.appUserAgent
import java.net.URI
import java.net.URISyntaxException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.put

/** `{id, component, event, data}` with `data.metadata.{url, v}`; root events use the `app` component. */
data class Envelope(val id: String, val component: String, val event: String, val data: JsonObject) {
    fun string(key: String): String? = (data[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
}

object BridgeCodec {
    const val APP = "app"

    fun decode(raw: String?): Envelope? {
        val root = try {
            Json.parseToJsonElement(raw ?: return null) as? JsonObject
        } catch (e: IllegalArgumentException) {
            null
        } ?: return null
        val id = root.text("id") ?: return null
        val component = root.text("component") ?: return null
        val event = root.text("event") ?: return null
        val data = root["data"] as? JsonObject ?: return null
        val metadata = data["metadata"] as? JsonObject ?: return null
        if (metadata.text("url", allowEmpty = true) == null) return null
        val v = (metadata["v"] as? JsonPrimitive)?.takeUnless { it.isString }?.doubleOrNull ?: return null
        if (v < 1 || v != Math.floor(v)) return null
        return Envelope(id, component, event, data)
    }

    fun withMetadata(data: JsonObject, url: String): JsonObject = JsonObject(
        data + ("metadata" to buildJsonObject {
            put("url", url)
            put("v", APP_BRIDGE_LEVEL)
        }),
    )

    /** The one reply to [request], echoing its id, component and event. */
    fun reply(request: Envelope, data: JsonObject, url: String): String = buildJsonObject {
        put("id", request.id)
        put("component", request.component)
        put("event", request.event)
        put("data", withMetadata(data, url))
    }.toString()

    fun receiveScript(reply: String): String = script("window.__par&&window.__par.receive($reply)")

    fun emitScript(event: String, data: JsonObject, url: String): String =
        script("window.__par&&window.__par.emit(${JsonPrimitive(event)},${withMetadata(data, url)})")

    // JSON is a JavaScript literal except for these two line terminators in older engines.
    private fun script(source: String) = source.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")

    private fun JsonObject.text(key: String, allowEmpty: Boolean = false): String? =
        (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content?.takeIf { allowEmpty || it.isNotEmpty() }
}

object Origins {
    /** `scheme://host[:port]` of an http(s) URL with the default port dropped, or null. */
    fun of(url: String?): String? {
        val uri = try {
            URI(url?.trim() ?: return null)
        } catch (e: URISyntaxException) {
            return null
        }
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") return null
        val host = uri.host?.lowercase() ?: return null
        if (uri.rawUserInfo != null) return null
        val port = uri.port.takeUnless { it == -1 || it == if (scheme == "https") 443 else 80 }
        return if (port == null) "$scheme://$host" else "$scheme://$host:$port"
    }

    /** Scheme, host and port exactly. */
    fun same(allowed: String, candidate: String?): Boolean {
        val expected = of(allowed) ?: return false
        return of(candidate) == expected
    }
}

/** The stock WebView user agent, one space, then the app token (AGENTS.md wire rules). */
fun webViewUserAgent(stock: String, versionCode: Int): String = "${stock.trimEnd()} ${appUserAgent(versionCode)}"
