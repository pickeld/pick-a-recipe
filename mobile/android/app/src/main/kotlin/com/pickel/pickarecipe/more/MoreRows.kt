package com.pickel.pickarecipe.more

import android.app.UiModeManager
import android.content.Context
import android.os.Build
import androidx.annotation.DrawableRes
import androidx.annotation.StringRes
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.edit
import com.pickel.pickarecipe.R
import java.net.URI

sealed interface MoreAction {
    /** A web route from contracts/parity.yaml with `tab: more`. */
    data class OpenPath(val path: String) : MoreAction

    data object ChangeServer : MoreAction

    data object ChooseAppearance : MoreAction

    /** API 31+: wallpaper (Material You) or brand colours for the native chrome; a switch. */
    data object DynamicColour : MoreAction

    /** The system's per-app language page on API 33+, else the in-app picker (P1-9). */
    data class ChooseLanguage(val perApp: Boolean) : MoreAction

    /** The server's public privacy policy, opened in the browser: it is not a web-app route. */
    data class OpenPrivacy(val url: String) : MoreAction

    data object SignOut : MoreAction

    /** API 34+ without the full-screen intent grant: the system page that lets a timer ring over the lock screen. */
    data object LockScreenTimers : MoreAction

    /** API 36.1+ with promoted notifications off: the system page that lets a running timer be a Live Update. */
    data object LiveTimers : MoreAction

    /** P3-3: a redacted plain-text report, shared only through the system share sheet. */
    data object ShareDiagnostics : MoreAction
}

data class MoreRow(
    @param:StringRes val title: Int,
    @param:DrawableRes val icon: Int,
    val action: MoreAction,
    /** Shown left to right under the title, whatever the layout direction. */
    val server: String? = null,
    /** A line under the title in the app's language. */
    @param:StringRes val hint: Int? = null,
)

/** The lock-screen row shows only from API 34, where the full-screen intent grant can be missing. */
fun lockScreenTimersBlocked(sdkInt: Int, canUseFullScreenIntent: Boolean): Boolean =
    sdkInt >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE && !canUseFullScreenIntent

/** The Live Updates row shows only where the system has them (API 36.1+) and the user turned them off. */
fun liveTimersBlocked(liveUpdateSupported: Boolean, canPostPromoted: Boolean): Boolean = liveUpdateSupported && !canPostPromoted

/** `<origin>/privacy?lang=<language>` of [server], or null when it has no scheme and host. */
fun privacyUrl(server: String, language: String): String? {
    val uri = runCatching { URI(server) }.getOrNull() ?: return null
    val scheme = uri.scheme ?: return null
    val authority = uri.rawAuthority?.takeIf { uri.host != null } ?: return null
    return "$scheme://$authority/privacy?lang=$language"
}

fun moreRows(
    server: String,
    sdkInt: Int,
    language: String = "en",
    fullScreenBlocked: Boolean = false,
    liveBlocked: Boolean = false,
    /** DynamicColors.isDynamicColorAvailable(): off on API 31-32 makers outside Material's allowlist. */
    dynamicColourAvailable: Boolean = true,
): List<MoreRow> = listOfNotNull(
    MoreRow(R.string.more_tasks, R.drawable.ic_more_tasks, MoreAction.OpenPath("/tasks")),
    MoreRow(R.string.more_import, R.drawable.ic_more_import, MoreAction.OpenPath("/import")),
    MoreRow(R.string.more_cook_log, R.drawable.ic_more_cook_log, MoreAction.OpenPath("/cook-log")),
    MoreRow(R.string.more_settings, R.drawable.ic_more_settings, MoreAction.OpenPath("/settings")),
    MoreRow(R.string.more_server_account, R.drawable.ic_more_server, MoreAction.ChangeServer, server = server),
    MoreRow(R.string.more_appearance, R.drawable.ic_more_appearance, MoreAction.ChooseAppearance),
    MoreRow(R.string.more_dynamic_colour, R.drawable.ic_more_dynamic_colour, MoreAction.DynamicColour, hint = R.string.more_dynamic_colour_hint)
        .takeIf { sdkInt >= Build.VERSION_CODES.S && dynamicColourAvailable },
    MoreRow(
        R.string.more_language,
        R.drawable.ic_more_language,
        MoreAction.ChooseLanguage(perApp = sdkInt >= Build.VERSION_CODES.TIRAMISU),
    ),
    MoreRow(R.string.timers_lock_screen_row, R.drawable.ic_timer, MoreAction.LockScreenTimers, hint = R.string.timers_lock_screen_hint)
        .takeIf { fullScreenBlocked },
    MoreRow(R.string.timers_live_row, R.drawable.ic_timer, MoreAction.LiveTimers, hint = R.string.timers_live_hint)
        .takeIf { liveBlocked },
    privacyUrl(server, language)?.let { MoreRow(R.string.more_privacy, R.drawable.ic_more_privacy, MoreAction.OpenPrivacy(it)) },
    MoreRow(R.string.diagnostics_row, R.drawable.ic_more_diagnostics, MoreAction.ShareDiagnostics),
    MoreRow(R.string.more_sign_out, R.drawable.ic_more_sign_out, MoreAction.SignOut),
)

/** [uiMode] is UiModeManager's value (API 31+), [nightMode] AppCompatDelegate's (below). */
enum class Appearance(@param:StringRes val label: Int, val uiMode: Int, val nightMode: Int) {
    System(R.string.more_appearance_system, UiModeManager.MODE_NIGHT_AUTO, AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM),
    Light(R.string.more_appearance_light, UiModeManager.MODE_NIGHT_NO, AppCompatDelegate.MODE_NIGHT_NO),
    Dark(R.string.more_appearance_dark, UiModeManager.MODE_NIGHT_YES, AppCompatDelegate.MODE_NIGHT_YES),
    ;

    fun isDark(systemDark: Boolean) = when (this) {
        System -> systemDark
        Light -> false
        Dark -> true
    }
}

/** Which API applies the choice: UiModeManager from API 31, AppCompat below. */
fun appliesThroughUiModeManager(sdkInt: Int): Boolean = sdkInt >= Build.VERSION_CODES.S

/**
 * The app's light or dark choice. On API 31+ it goes to UiModeManager, which
 * keeps it across restarts. Below that it goes to AppCompatDelegate, which
 * keeps it only in memory, so [applyStored] runs again at process start. Every
 * activity that draws is an AppCompatActivity on a DayNight theme, so either
 * way the activity's uiMode follows the choice, and with it the Compose theme
 * (isSystemInDarkTheme), the system bars, and the WebView's
 * prefers-color-scheme, which it takes from the activity theme's isLightTheme.
 */
class AppearanceStore(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("appearance", Context.MODE_PRIVATE)

    fun read(): Appearance = prefs.getString(KEY, null)?.let { name -> Appearance.entries.find { it.name == name } }
        ?: Appearance.System

    fun write(appearance: Appearance) {
        prefs.edit { putString(KEY, appearance.name) }
        // The same test as appliesThroughUiModeManager, spelled out so lint sees the API check.
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            app.getSystemService(UiModeManager::class.java)?.setApplicationNightMode(appearance.uiMode)
        } else {
            AppCompatDelegate.setDefaultNightMode(appearance.nightMode)
        }
    }

    /** From Application.onCreate, before any activity starts, so none is recreated. */
    fun applyStored() {
        if (!appliesThroughUiModeManager(Build.VERSION.SDK_INT)) AppCompatDelegate.setDefaultNightMode(read().nightMode)
    }

    private companion object {
        const val KEY = "mode"
    }
}
