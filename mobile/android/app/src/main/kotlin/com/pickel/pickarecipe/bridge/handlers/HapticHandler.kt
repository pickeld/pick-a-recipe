package com.pickel.pickarecipe.bridge.handlers

import android.annotation.SuppressLint
import android.os.Build
import android.view.HapticFeedbackConstants
import com.pickel.pickarecipe.bridge.BridgeHandler

/**
 * `haptic.play` styles as system feedback constants, played with
 * View.performHapticFeedback so the user's touch feedback setting applies
 * (never a raw Vibrator). A newer constant has the closest older one below its
 * API: SEGMENT_TICK (34) for a selection change, else CLOCK_TICK; CONFIRM and
 * REJECT (30) for success and for warning or error, else VIRTUAL_KEY and
 * LONG_PRESS. Null for a style the contract lacks.
 */
@SuppressLint("InlinedApi") // The constants are compile-time ints, used only when [sdk] has them.
fun hapticConstant(style: String?, sdk: Int = Build.VERSION.SDK_INT): Int? = when (style) {
    "selection" -> if (sdk >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) HapticFeedbackConstants.SEGMENT_TICK else HapticFeedbackConstants.CLOCK_TICK
    "light" -> HapticFeedbackConstants.KEYBOARD_TAP
    "medium" -> HapticFeedbackConstants.VIRTUAL_KEY
    "heavy" -> HapticFeedbackConstants.LONG_PRESS
    "success" -> if (sdk >= Build.VERSION_CODES.R) HapticFeedbackConstants.CONFIRM else HapticFeedbackConstants.VIRTUAL_KEY
    "warning", "error" -> if (sdk >= Build.VERSION_CODES.R) HapticFeedbackConstants.REJECT else HapticFeedbackConstants.LONG_PRESS
    else -> null
}

/**
 * The native haptic the platform expects without a web request: a pull that
 * starts a refresh (GESTURE_THRESHOLD_ACTIVATE on 34+, else CONTEXT_CLICK).
 * A tab re-tap plays none, as Material navigation bars don't.
 */
@SuppressLint("InlinedApi")
fun refreshHaptic(sdk: Int = Build.VERSION.SDK_INT): Int =
    if (sdk >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) HapticFeedbackConstants.GESTURE_THRESHOLD_ACTIVATE else HapticFeedbackConstants.CONTEXT_CLICK

/** Fire and forget on the web side (`post`); only the page on screen plays, from its own view. */
val HapticHandler = BridgeHandler { request, context, reply ->
    val constant = hapticConstant(request.data.text("style")) ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
    if (!context.visible) return@BridgeHandler reply.send(outcome("notVisible"))
    context.view.performHapticFeedback(constant)
    reply.send(outcome())
}
