package com.pickel.pickarecipe.bridge

import android.view.View
import androidx.fragment.app.FragmentActivity
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Where a request came from: the activity, the asking page's view, and whether that page is on screen. */
interface BridgeContext {
    val activity: FragmentActivity
    val view: View
    val visible: Boolean

    /** Sends an app event to the asking page once its document can take one (P1-9). */
    fun emit(event: String, data: JsonObject) {}

    /** QA bug E: [close] runs if the asking document goes first; the result forgets it. */
    fun onDocumentGone(close: () -> Unit): () -> Unit = {}
}

fun BridgeContext(
    activity: FragmentActivity,
    view: View,
    visible: Boolean,
    onEmit: (String, JsonObject) -> Unit = { _, _ -> },
    onGone: (() -> Unit) -> (() -> Unit) = { {} },
): BridgeContext = object : BridgeContext {
    override val activity = activity
    override val view = view
    override val visible = visible
    override fun emit(event: String, data: JsonObject) = onEmit(event, data)
    override fun onDocumentGone(close: () -> Unit) = onGone(close)
}

/**
 * The one reply to one request. Only the first [send] goes out, so a dialog
 * whose choice also dismisses it still answers once.
 */
class BridgeReply(private val post: (JsonObject) -> Unit) {
    var sent = false
        private set

    fun send(data: JsonObject) {
        if (sent) return
        sent = true
        post(data)
    }

    fun error(code: String) = send(buildJsonObject { put("error", code) })
}

/** Handles one `component.event`; it must [BridgeReply.send] exactly once, now or when the user chooses. */
fun interface BridgeHandler {
    fun handle(request: Envelope, context: BridgeContext, reply: BridgeReply)
}

/** P2-2: the bridge's handler registry, keyed by `component.event`. */
class BridgeHandlers(private val handlers: Map<String, BridgeHandler>) {
    /** Component names with at least one handler, for `data-bridge-components`; never the reserved root `app`. */
    val components: List<String> get() = handlers.keys.map { it.substringBefore('.') }.distinct() - BridgeCodec.APP

    /**
     * False when nothing handles [request], and the caller answers it. A
     * handler that throws answers `{error: "failed"}` unless it already replied.
     */
    fun dispatch(request: Envelope, context: BridgeContext, post: (JsonObject) -> Unit): Boolean {
        val handler = handlers[key(request.component, request.event)] ?: return false
        val reply = BridgeReply(post)
        try {
            handler.handle(request, context, reply)
        } catch (e: RuntimeException) {
            reply.error("failed")
        }
        return true
    }

    companion object {
        fun key(component: String, event: String) = "$component.$event"
    }
}
