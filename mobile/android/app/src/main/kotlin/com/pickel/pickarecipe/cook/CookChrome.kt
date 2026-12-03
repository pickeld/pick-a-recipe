package com.pickel.pickarecipe.cook

import android.app.Activity
import android.content.pm.ActivityInfo
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat

/**
 * P2-6: cook mode, the screen a `fullscreen` route opens (`/library/:recipeId/cook` in
 * parity.yaml), hides the status and navigation bars until a swipe reveals them, and is the
 * only screen on a phone that turns to landscape. Back leaves it like any pushed screen.
 */
object CookChrome {
    /** Material's medium width class and up: tablets and unfolded foldables, either way round. */
    const val LARGE_SCREEN_DP = 600

    /**
     * Landscape follows the user's rotation setting in cook mode, and everywhere on a large
     * screen, whose web pages lay out for both (Android 16 ignores the lock there anyway, older
     * releases would letterbox a tablet held landscape); a phone stays portrait elsewhere.
     */
    fun orientation(cook: Boolean, largeScreen: Boolean = false): Int =
        if (cook || largeScreen) ActivityInfo.SCREEN_ORIENTATION_USER else ActivityInfo.SCREEN_ORIENTATION_USER_PORTRAIT

    /** Call again when the configuration changes: a fold or unfold crosses [LARGE_SCREEN_DP]. */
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
        val wanted = orientation(cook, activity.resources.configuration.smallestScreenWidthDp >= LARGE_SCREEN_DP)
        if (activity.requestedOrientation != wanted) activity.requestedOrientation = wanted
    }
}
