package com.pickel.pickarecipe.bridge.handlers

import android.annotation.SuppressLint
import android.os.Build
import android.view.HapticFeedbackConstants
import com.pickel.pickarecipe.bridge.BridgeHandler

/**
 * `haptic.play` styles as system feedback constants, so the user's touch
 * feedback setting applies. CONFIRM and REJECT need API 30; below it the
 * closest older constant stands in. Null for a style the contract lacks.
 */
@SuppressLint("InlinedApi") // The constants are compile-time ints, used only when [sdk] has them.
fun hapticConstant(style: String?, sdk: Int = Build.VERSION.SDK_INT): Int? = when (style) {
    "selection" -> HapticFeedbackConstants.CLOCK_TICK
    "light" -> HapticFeedbackConstants.KEYBOARD_TAP
    "medium" -> HapticFeedbackConstants.VIRTUAL_KEY
    "heavy" -> HapticFeedbackConstants.LONG_PRESS
    "success" -> if (sdk >= Build.VERSION_CODES.R) HapticFeedbackConstants.CONFIRM else HapticFeedbackConstants.VIRTUAL_KEY
    "warning", "error" -> if (sdk >= Build.VERSION_CODES.R) HapticFeedbackConstants.REJECT else HapticFeedbackConstants.LONG_PRESS
    else -> null
}

/** Fire and forget on the web side (`post`); only the page on screen plays, from its own view. */
val HapticHandler = BridgeHandler { request, context, reply ->
    val constant = hapticConstant(request.data.text("style")) ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
    if (!context.visible) return@BridgeHandler reply.send(outcome("notVisible"))
    context.view.performHapticFeedback(constant)
    reply.send(outcome())
}
