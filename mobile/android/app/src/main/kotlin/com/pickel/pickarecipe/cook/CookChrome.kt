package com.pickel.pickarecipe.cook

import android.app.Activity
import android.content.pm.ActivityInfo
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat

/**
 * P2-6: cook mode, the screen a `fullscreen` route opens (`/library/:recipeId/cook` in
 * parity.yaml), hides the status and navigation bars until a swipe reveals them, and is the
 * only screen that turns to landscape. Back leaves it like any pushed screen.
 */
object CookChrome {
    /** Landscape follows the user's rotation setting in cook mode; everywhere else stays portrait. */
    fun orientation(cook: Boolean): Int =
        if (cook) ActivityInfo.SCREEN_ORIENTATION_USER else ActivityInfo.SCREEN_ORIENTATION_USER_PORTRAIT

    fun apply(activity: Activity, cook: Boolean) {
        val window = activity.window
        WindowCompat.getInsetsController(window, window.decorView).apply {
            if (cook) {
                systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                hide(WindowInsetsCompat.Type.systemBars())
            } else {
                show(WindowInsetsCompat.Type.systemBars())
            }
        }
        val wanted = orientation(cook)
        if (activity.requestedOrientation != wanted) activity.requestedOrientation = wanted
    }
}
