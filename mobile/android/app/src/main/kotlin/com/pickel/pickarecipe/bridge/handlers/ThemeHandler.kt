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

/** An activity that decides its system bars per screen (MainActivity, through StatusBars). */
fun interface ThemeHost {
    fun webThemeReported(light: Boolean)
}

/**
 * `theme.set` (fire and forget) from the page on screen; hidden ones change
 * nothing. A [ThemeHost] keeps it and applies its own rule (StatusBars: only
 * a fullscreen page is behind the bars); any other activity's bars follow it,
 * dark icons over a light page and light over a dark one.
 */
val ThemeHandler = BridgeHandler { request, context, reply ->
    val light = isLightAppearance(request.data) ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
    if (!context.visible) return@BridgeHandler reply.send(outcome("notVisible"))
    val activity = context.activity
    if (activity is ThemeHost) {
        activity.webThemeReported(light)
    } else {
        WindowCompat.getInsetsController(activity.window, activity.window.decorView).apply {
            isAppearanceLightStatusBars = light
            isAppearanceLightNavigationBars = light
        }
    }
    reply.send(outcome())
}
