package com.pickel.pickarecipe.nav.feel

import android.app.Activity
import android.content.res.Configuration
import androidx.core.view.WindowCompat

/** How the visible screen is presented, as the status bar sees it. */
enum class ScreenChrome {
    /** A tab or pushed screen: the root pads the bars, so the native window background is behind them. */
    PAGE,

    /**
     * A `modal` route's bottom sheet. Its dialog window is edge to edge with a transparent
     * status bar, so the dim scrim covers the bar too, and Material sets that window's icons.
     * The activity's bars stay on the native background beneath the scrim.
     */
    SHEET,

    /** Cook mode: the page is drawn behind the (hidden, swipe-revealed) bars. */
    FULLSCREEN,
}

/**
 * Whether the system bars get dark icons ("light" bars): true when what is behind them is light.
 * Only a fullscreen page sits behind the bars, so only there the web theme ([webLight], the last
 * `theme.set`) counts; everywhere else the native theme does ([nativeLight]), which also covers a
 * page that has not reported its theme yet. A web theme toggled apart from the app's own
 * appearance so never puts light icons over the white native toolbar.
 */
fun lightSystemBars(chrome: ScreenChrome, webLight: Boolean?, nativeLight: Boolean): Boolean = when (chrome) {
    ScreenChrome.FULLSCREEN -> webLight ?: nativeLight
    ScreenChrome.PAGE, ScreenChrome.SHEET -> nativeLight
}

/** Applies [lightSystemBars] to the activity window; the bars' visibility stays with CookChrome. */
class StatusBars(private val activity: Activity) {
    /** The visible page's last `theme.set`: true for light. */
    var webLight: Boolean? = null

    fun apply(chrome: ScreenChrome) {
        val night = activity.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
        val light = lightSystemBars(chrome, webLight, nativeLight = night != Configuration.UI_MODE_NIGHT_YES)
        val window = activity.window
        WindowCompat.getInsetsController(window, window.decorView).apply {
            if (isAppearanceLightStatusBars != light) isAppearanceLightStatusBars = light
            if (isAppearanceLightNavigationBars != light) isAppearanceLightNavigationBars = light
        }
    }
}
