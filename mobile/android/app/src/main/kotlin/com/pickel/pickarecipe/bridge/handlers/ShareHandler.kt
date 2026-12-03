package com.pickel.pickarecipe.bridge.handlers

import android.content.ActivityNotFoundException
import android.content.Intent
import com.pickel.pickarecipe.bridge.BridgeHandler
import java.net.URI
import java.net.URISyntaxException
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** `share.open`: `{url, title?, text?}` as the system share sheet's plain text. */
data class ShareRequest(val body: String, val title: String?) {
    companion object {
        fun parse(data: JsonObject): ShareRequest? {
            val url = data.text("url")?.takeIf(::isHttpUrl) ?: return null
            val text = data.text("text")?.trim()?.takeIf { it.isNotEmpty() }
            return ShareRequest(if (text == null) url else "$text\n$url", data.text("title")?.takeIf { it.isNotBlank() })
        }

        private fun isHttpUrl(raw: String): Boolean = try {
            val uri = URI(raw)
            uri.scheme?.lowercase() in setOf("http", "https") && !uri.host.isNullOrEmpty()
        } catch (e: URISyntaxException) {
            false
        }
    }
}

/** `{ok: true}`, or `{ok: false, error}`: the reply shape `platform.ts` reads for share, clipboard and download. */
internal fun outcome(error: String? = null): JsonObject = buildJsonObject {
    put("ok", error == null)
    error?.let { put("error", it) }
}

/** Acknowledges before the share sheet opens, as the wire rules ask of any picker. */
val ShareHandler = BridgeHandler { request, context, reply ->
    val share = ShareRequest.parse(request.data) ?: return@BridgeHandler reply.send(outcome("invalidUrl"))
    if (!context.visible) return@BridgeHandler reply.send(outcome("notVisible"))
    reply.send(outcome())
    val send = Intent(Intent.ACTION_SEND)
        .setType("text/plain")
        .putExtra(Intent.EXTRA_TEXT, share.body)
        .apply { share.title?.let { putExtra(Intent.EXTRA_SUBJECT, it).putExtra(Intent.EXTRA_TITLE, it) } }
    try {
        context.activity.startActivity(Intent.createChooser(send, null))
    } catch (e: ActivityNotFoundException) {
        // Every device has the system chooser; the page already has its answer either way.
    }
}
