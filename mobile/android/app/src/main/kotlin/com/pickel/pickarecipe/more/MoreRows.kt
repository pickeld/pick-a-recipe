package com.pickel.pickarecipe.more

import android.app.UiModeManager
import android.content.Context
import android.os.Build
import androidx.annotation.DrawableRes
import androidx.annotation.StringRes
import androidx.core.content.edit
import com.pickel.pickarecipe.R
import java.net.URI

sealed interface MoreAction {
    /** A web route from contracts/parity.yaml with `tab: more`. */
    data class OpenPath(val path: String) : MoreAction

    data object ChangeServer : MoreAction

    data object ChooseAppearance : MoreAction

    /** The system's per-app language page on API 33+, else the in-app picker (P1-9). */
    data class ChooseLanguage(val perApp: Boolean) : MoreAction

    /** The server's public privacy policy, opened in the browser: it is not a web-app route. */
    data class OpenPrivacy(val url: String) : MoreAction

    data object SignOut : MoreAction

    /** P3-3: a redacted plain-text report, shared only through the system share sheet. */
    data object ShareDiagnostics : MoreAction
}

data class MoreRow(
    @param:StringRes val title: Int,
    @param:DrawableRes val icon: Int,
    val action: MoreAction,
    /** Shown left to right under the title, whatever the layout direction. */
    val server: String? = null,
)

/** `<origin>/privacy?lang=<language>` of [server], or null when it has no scheme and host. */
fun privacyUrl(server: String, language: String): String? {
    val uri = runCatching { URI(server) }.getOrNull() ?: return null
    val scheme = uri.scheme ?: return null
    val authority = uri.rawAuthority?.takeIf { uri.host != null } ?: return null
    return "$scheme://$authority/privacy?lang=$language"
}

fun moreRows(server: String, sdkInt: Int, language: String = "en"): List<MoreRow> = listOfNotNull(
    MoreRow(R.string.more_tasks, R.drawable.ic_more_tasks, MoreAction.OpenPath("/tasks")),
    MoreRow(R.string.more_import, R.drawable.ic_more_import, MoreAction.OpenPath("/import")),
    MoreRow(R.string.more_cook_log, R.drawable.ic_more_cook_log, MoreAction.OpenPath("/cook-log")),
    MoreRow(R.string.more_settings, R.drawable.ic_more_settings, MoreAction.OpenPath("/settings")),
    MoreRow(R.string.more_server_account, R.drawable.ic_more_server, MoreAction.ChangeServer, server = server),
    MoreRow(R.string.more_appearance, R.drawable.ic_more_appearance, MoreAction.ChooseAppearance),
    MoreRow(
        R.string.more_language,
        R.drawable.ic_more_language,
        MoreAction.ChooseLanguage(perApp = sdkInt >= Build.VERSION_CODES.TIRAMISU),
    ),
    privacyUrl(server, language)?.let { MoreRow(R.string.more_privacy, R.drawable.ic_more_privacy, MoreAction.OpenPrivacy(it)) },
    MoreRow(R.string.diagnostics_row, R.drawable.ic_more_diagnostics, MoreAction.ShareDiagnostics),
    MoreRow(R.string.more_sign_out, R.drawable.ic_more_sign_out, MoreAction.SignOut),
)

enum class Appearance(@param:StringRes val label: Int, val uiMode: Int) {
    System(R.string.more_appearance_system, UiModeManager.MODE_NIGHT_AUTO),
    Light(R.string.more_appearance_light, UiModeManager.MODE_NIGHT_NO),
    Dark(R.string.more_appearance_dark, UiModeManager.MODE_NIGHT_YES),
    ;

    fun isDark(systemDark: Boolean) = when (this) {
        System -> systemDark
        Light -> false
        Dark -> true
    }
}

/**
 * The app's light or dark choice. Main has no AppCompat, so on API 31+ it goes
 * to UiModeManager, which keeps it and applies it to every activity; below
 * that it is only stored, and the shell passes [Appearance.isDark] to its theme.
 */
class AppearanceStore(context: Context) {
    private val app = context.applicationContext
    private val prefs = app.getSharedPreferences("appearance", Context.MODE_PRIVATE)

    fun read(): Appearance = prefs.getString(KEY, null)?.let { name -> Appearance.entries.find { it.name == name } }
        ?: Appearance.System

    fun write(appearance: Appearance) {
        prefs.edit { putString(KEY, appearance.name) }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            app.getSystemService(UiModeManager::class.java)?.setApplicationNightMode(appearance.uiMode)
        }
    }

    private companion object {
        const val KEY = "mode"
    }
}
