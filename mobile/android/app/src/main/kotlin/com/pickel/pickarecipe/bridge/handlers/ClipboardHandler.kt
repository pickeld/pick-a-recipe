package com.pickel.pickarecipe.bridge.handlers

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.bridge.BridgeHandler

/**
 * `clipboard.write`: `{text}` as plain text. Android 13 and later confirm the
 * copy themselves; the page shows its own confirmation, so nothing native does.
 */
val ClipboardHandler = BridgeHandler { request, context, reply ->
    val text = request.data.text("text") ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
    if (text.length > MAX_CLIP_CHARS) return@BridgeHandler reply.send(outcome("tooLarge"))
    if (!context.visible) return@BridgeHandler reply.send(outcome("notVisible"))
    val activity = context.activity
    val clipboard = activity.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
        ?: return@BridgeHandler reply.send(outcome("unavailable"))
    clipboard.setPrimaryClip(ClipData.newPlainText(activity.getString(R.string.app_name), text))
    reply.send(outcome())
}

/** Well under the binder transaction limit, so a huge copy is refused instead of crashing the app. */
const val MAX_CLIP_CHARS = 256 * 1024
