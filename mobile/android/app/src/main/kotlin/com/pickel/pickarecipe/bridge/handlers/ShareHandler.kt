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

/**
 * Acknowledges before the share sheet shows, as the wire rules ask of any picker: `startActivity`
 * only queues the chooser, which appears after this reply. PAR-069: a device with nothing to
 * handle it answers `noShareTarget` instead of `opened`, so the page can fall back.
 */
val ShareHandler = BridgeHandler { request, context, reply ->
    val share = ShareRequest.parse(request.data) ?: return@BridgeHandler reply.send(outcome("invalidUrl"))
    if (!context.visible) return@BridgeHandler reply.send(outcome("notVisible"))
    val send = Intent(Intent.ACTION_SEND)
        .setType("text/plain")
        .putExtra(Intent.EXTRA_TEXT, share.body)
        .apply { share.title?.let { putExtra(Intent.EXTRA_SUBJECT, it).putExtra(Intent.EXTRA_TITLE, it) } }
    reply.send(startOutcome { context.activity.startActivity(Intent.createChooser(send, null)) })
}

/**
 * [start]'s reply: `{ok: true}` once it queued the activity, `noShareTarget` when nothing can
 * handle it ([nothingHandles], an `ActivityNotFoundException`). Anything else still throws.
 */
internal fun startOutcome(
    nothingHandles: (Exception) -> Boolean = { it is ActivityNotFoundException },
    start: () -> Unit,
): JsonObject = try {
    start()
    outcome()
} catch (e: Exception) {
    if (!nothingHandles(e)) throw e
    outcome("noShareTarget")
}
