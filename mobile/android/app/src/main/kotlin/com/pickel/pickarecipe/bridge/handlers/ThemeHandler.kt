package com.pickel.pickarecipe.bridge.handlers

import androidx.core.view.WindowCompat
import com.pickel.pickarecipe.bridge.BridgeHandler
import kotlinx.serialization.json.JsonObject

/** `theme.set`'s `appearance`: true for light, false for dark, null for anything else. */
fun isLightAppearance(data: JsonObject): Boolean? = when (data.text("appearance")) {
    "light" -> true
    "dark" -> false
    else -> null
}

/**
 * `theme.set` (fire and forget): the system bars' icons follow the web
 * theme of the page on screen, dark icons over a light page and light over
 * a dark one. Every WebView reports; hidden ones change nothing.
 */
val ThemeHandler = BridgeHandler { request, context, reply ->
    val light = isLightAppearance(request.data) ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
    if (!context.visible) return@BridgeHandler reply.send(outcome("notVisible"))
    val window = context.activity.window
    WindowCompat.getInsetsController(window, window.decorView).apply {
        isAppearanceLightStatusBars = light
        isAppearanceLightNavigationBars = light
    }
    reply.send(outcome())
}
