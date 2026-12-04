package com.pickel.pickarecipe.ui.theme

import android.app.Application
import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import androidx.core.content.edit
import com.google.android.material.color.DynamicColors
import com.google.android.material.color.DynamicColorsOptions

/**
 * Material You: the native chrome (tab bar, More, sheets, dialogs, the Compose screens) takes
 * its colours from the wallpaper on API 31+, unless the user turned it off in Appearance.
 * Off, or below API 31, it keeps the brand colours. Window and WebView backgrounds stay the
 * brand's either way (themes.xml sets android:windowBackground, which the overlay leaves
 * alone), so the first paint still matches the web page and the system bar icons, which
 * follow light or dark only, keep their contrast. The web page's own theme is the web's.
 *
 * [available] is Material's DynamicColors.isDynamicColorAvailable(): on API 31 and 32 it holds
 * only for the makers on Material's allowlist, and without it the XML views never get the
 * overlay. Compose follows the same answer, so the two halves never show different schemes.
 */
fun usesDynamicColour(sdkInt: Int, enabled: Boolean, available: Boolean): Boolean =
    enabled && available && sdkInt >= Build.VERSION_CODES.S

/** The Appearance option. Shares the "appearance" preferences with AppearanceStore's mode. */
class DynamicColourStore(private val prefs: SharedPreferences) {
    constructor(context: Context) : this(
        context.applicationContext.getSharedPreferences("appearance", Context.MODE_PRIVATE),
    )

    var enabled: Boolean
        get() = prefs.getBoolean(KEY, DEFAULT)
        set(value) = prefs.edit { putBoolean(KEY, value) }

    /** Whether this device and the stored option give dynamic colours now. */
    val active: Boolean get() = usesDynamicColour(Build.VERSION.SDK_INT, enabled, DynamicColors.isDynamicColorAvailable())

    companion object {
        const val DEFAULT = true
        private const val KEY = "dynamic_colour"

        /**
         * From Application.onCreate: every activity created after this gets the wallpaper
         * overlay while the option is on. The precondition reads the option at each creation,
         * so a change reaches new activities and a recreated one without restarting the app.
         */
        fun install(app: Application) {
            val store = DynamicColourStore(app)
            val options = DynamicColorsOptions.Builder().setPrecondition { _, _ -> store.active }.build()
            DynamicColors.applyToActivitiesIfAvailable(app, options)
        }
    }
}
