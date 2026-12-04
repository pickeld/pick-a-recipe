package com.pickel.pickarecipe.more

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.LayoutInflater
import android.view.ViewGroup
import android.widget.Toast
import androidx.annotation.StringRes
import androidx.browser.customtabs.CustomTabsIntent
import androidx.core.app.NotificationManagerCompat
import androidx.core.net.toUri
import androidx.compose.foundation.clickable
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.traversalIndex
import androidx.core.text.BidiFormatter
import androidx.core.text.TextDirectionHeuristicsCompat
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.google.android.material.color.DynamicColors
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.diagnostics.DiagnosticsReport
import com.pickel.pickarecipe.diagnostics.DiagnosticsShare
import com.pickel.pickarecipe.locale.AppLocales
import com.pickel.pickarecipe.locale.LanguageChoice
import com.pickel.pickarecipe.nav.MoreScreenFactory
import com.pickel.pickarecipe.nav.ShellHost
import com.pickel.pickarecipe.timers.TimerNotices
import com.pickel.pickarecipe.ui.theme.DynamicColourStore
import com.pickel.pickarecipe.ui.theme.PickARecipeTheme
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** The native More tab. */
class MoreFragment : Fragment() {
    /** Looked up each time, so a fragment the system recreated finds the new host. */
    private val shell get() = (parentFragment as? ShellHost) ?: (activity as? ShellHost)

    object Factory : MoreScreenFactory {
        override fun create(): Fragment = MoreFragment()
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?) =
        ComposeView(requireContext()).apply {
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnViewTreeLifecycleDestroyed)
            val server = shell?.server.orEmpty()
            val language = AppLocales.current(requireContext()).code
            val store = AppearanceStore(requireContext())
            val dynamicColour = DynamicColourStore(requireContext())
            setContent {
                var appearance by remember { mutableStateOf(store.read()) }
                PickARecipeTheme(darkTheme = appearance.isDark(isSystemInDarkTheme())) {
                    val blocked = fullScreenBlocked
                    val live = liveBlocked
                    MoreList(
                        rows = remember(blocked, live) { moreRows(server, Build.VERSION.SDK_INT, language, blocked, live, DynamicColors.isDynamicColorAvailable()) },
                        appearance = appearance,
                        dynamicColour = remember { dynamicColour.enabled },
                        // P1-9: read once; a change recreates the activity and this fragment with it.
                        languages = remember { LanguageFlow(AppLocales.choice(), AppLocales::choose, ::openLanguageSettings) },
                        onAppearance = {
                            appearance = it
                            store.write(it)
                        },
                        // Like a night-mode change: the activity and its theme are made again.
                        onDynamicColour = {
                            dynamicColour.enabled = it
                            activity?.recreate()
                        },
                        onAction = ::perform,
                        scrollTop = scrollTop,
                    )
                }
            }
        }

    /** The last [scrollToTop] ask: a new value scrolls the list. */
    private var scrollTop by mutableStateOf<ScrollTop?>(null)

    /** P3-3: the More tab tapped again at its root; smooth when [animate] (Motion: Reduce Motion off). */
    fun scrollToTop(animate: Boolean) {
        scrollTop = ScrollTop((scrollTop?.count ?: 0) + 1, animate)
    }

    /** Read again on each return, so the row goes once the user allows it in the system page. */
    private var fullScreenBlocked by mutableStateOf(false)
    private var liveBlocked by mutableStateOf(false)

    override fun onResume() {
        super.onResume()
        fullScreenBlocked = lockScreenTimersBlocked(Build.VERSION.SDK_INT, TimerNotices.canFullScreen(requireContext()))
        liveBlocked = liveTimersBlocked(
            TimerNotices.liveUpdateSupported(),
            NotificationManagerCompat.from(requireContext()).canPostPromotedNotifications(),
        )
    }

    private fun perform(action: MoreAction) {
        when (action) {
            is MoreAction.OpenPath -> shell?.openPath(action.path)
            MoreAction.ChangeServer -> shell?.changeServer()
            MoreAction.SignOut -> shell?.signOut()
            is MoreAction.OpenPrivacy -> openInBrowser(action.url)
            MoreAction.ShareDiagnostics -> shareDiagnostics()
            MoreAction.LockScreenTimers -> openFullScreenIntentSettings()
            MoreAction.LiveTimers -> openPromotionSettings()
            is MoreAction.ChooseLanguage -> Unit
            MoreAction.ChooseAppearance -> Unit
            MoreAction.DynamicColour -> Unit
        }
    }

    /** A Custom Tab, else any browser; a toast when the device has none. */
    private fun openInBrowser(url: String) {
        val context = requireContext()
        val uri = url.toUri()
        try {
            CustomTabsIntent.Builder().build().launchUrl(context, uri)
        } catch (e: ActivityNotFoundException) {
            try {
                startActivity(Intent(Intent.ACTION_VIEW, uri))
            } catch (e: ActivityNotFoundException) {
                Toast.makeText(context, R.string.more_privacy_unavailable, Toast.LENGTH_LONG).show()
            }
        }
    }

    /** P3-3: after the confirm in [MoreList]; the report is built and written off the main thread. */
    private fun shareDiagnostics() {
        val context = requireContext().applicationContext
        val server = shell?.server
        viewLifecycleOwner.lifecycleScope.launch {
            val (report, file) = withContext(Dispatchers.IO) {
                val report = DiagnosticsReport.build(DiagnosticsShare.collect(context, server))
                report to DiagnosticsShare.writeReport(context, report)
            }
            DiagnosticsShare.share(activity ?: return@launch, report, file)
        }
    }

    /** API 34+: the system page for this app's full-screen intents. */
    private fun openFullScreenIntentSettings() {
        val context = requireContext()
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE) return
        val intent = Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.fromParts("package", context.packageName, null))
        try {
            startActivity(intent)
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(context, R.string.timers_lock_screen_unavailable, Toast.LENGTH_LONG).show()
        }
    }

    /** API 36+: the system page for this app's Live Updates; it takes the package as an extra. */
    private fun openPromotionSettings() {
        val context = requireContext()
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.BAKLAVA) return
        val intent = Intent(Settings.ACTION_APP_NOTIFICATION_PROMOTION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName)
        try {
            startActivity(intent)
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(context, R.string.timers_lock_screen_unavailable, Toast.LENGTH_LONG).show()
        }
    }

    /** API 33+: the system's per-app language page; the in-app picker covers older releases. */
    private fun openLanguageSettings() {
        val context = requireContext()
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        val intent = Intent(Settings.ACTION_APP_LOCALE_SETTINGS, Uri.fromParts("package", context.packageName, null))
        try {
            startActivity(intent)
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(context, R.string.more_language_unavailable, Toast.LENGTH_LONG).show()
        }
    }
}

private data class ScrollTop(val count: Int, val animate: Boolean)

@Composable
private fun MoreList(
    rows: List<MoreRow>,
    appearance: Appearance,
    dynamicColour: Boolean,
    languages: LanguageFlow,
    onAppearance: (Appearance) -> Unit,
    onDynamicColour: (Boolean) -> Unit,
    onAction: (MoreAction) -> Unit,
    scrollTop: ScrollTop?,
) {
    val list = rememberLazyListState()
    LaunchedEffect(scrollTop) {
        if (scrollTop == null) return@LaunchedEffect
        if (scrollTop.animate) list.animateScrollToItem(0) else list.scrollToItem(0)
    }
    var choosingAppearance by remember { mutableStateOf(false) }
    var choosingLanguage by remember { mutableStateOf(false) }
    var confirmingSignOut by remember { mutableStateOf(false) }
    var confirmingDiagnostics by remember { mutableStateOf(false) }
    Surface(Modifier.fillMaxSize()) {
        LazyColumn(state = list, contentPadding = WindowInsets.safeDrawing.asPaddingValues()) {
            items(rows, key = { it.title }) { row ->
                if (row.action == MoreAction.DynamicColour) {
                    SwitchRowItem(row, dynamicColour, onDynamicColour)
                    return@items
                }
                MoreRowItem(row, appearance, languages.current) {
                    when (row.action) {
                        MoreAction.ChooseAppearance -> choosingAppearance = true
                        // P1-9: below API 33 the app keeps its own language; from 33 the system's page does.
                        // Either way the change reloads every page, so it waits for a confirm (LanguageFlow).
                        MoreAction.ChooseLanguage(perApp = false) -> choosingLanguage = true
                        MoreAction.ChooseLanguage(perApp = true) -> languages.systemPage()
                        MoreAction.SignOut -> confirmingSignOut = true
                        MoreAction.ShareDiagnostics -> confirmingDiagnostics = true
                        else -> onAction(row.action)
                    }
                }
            }
        }
    }
    if (choosingAppearance) {
        ChoiceDialog(R.string.more_appearance, Appearance.entries, appearance, { it.label }, onDismiss = { choosingAppearance = false }) {
            choosingAppearance = false
            onAppearance(it)
        }
    }
    if (choosingLanguage) {
        ChoiceDialog(R.string.more_language, LanguageChoice.entries, languages.current, { it.label }, onDismiss = { choosingLanguage = false }) {
            choosingLanguage = false
            languages.picked(it)
        }
    }
    if (languages.pending != null) {
        AlertDialog(
            onDismissRequest = languages::cancel,
            title = { Text(stringResource(R.string.more_language)) },
            text = { Text(stringResource(R.string.more_language_reload_body)) },
            confirmButton = { TextButton(onClick = languages::confirm, ConfirmLast) { Text(stringResource(R.string.more_language_change)) } },
            dismissButton = { TextButton(onClick = languages::cancel) { Text(stringResource(R.string.more_cancel)) } },
        )
    }
    if (confirmingDiagnostics) {
        AlertDialog(
            onDismissRequest = { confirmingDiagnostics = false },
            title = { Text(stringResource(R.string.diagnostics_confirm_title)) },
            text = { Text(stringResource(R.string.diagnostics_confirm_body)) },
            confirmButton = {
                TextButton(onClick = {
                    confirmingDiagnostics = false
                    onAction(MoreAction.ShareDiagnostics)
                }, ConfirmLast) { Text(stringResource(R.string.diagnostics_share)) }
            },
            dismissButton = {
                TextButton(onClick = { confirmingDiagnostics = false }) { Text(stringResource(R.string.more_cancel)) }
            },
        )
    }
    if (confirmingSignOut) {
        AlertDialog(
            onDismissRequest = { confirmingSignOut = false },
            title = { Text(stringResource(R.string.more_sign_out_confirm_title)) },
            text = { Text(stringResource(R.string.more_sign_out_confirm_body)) },
            confirmButton = {
                TextButton(onClick = {
                    confirmingSignOut = false
                    onAction(MoreAction.SignOut)
                }, ConfirmLast) { Text(stringResource(R.string.more_sign_out)) }
            },
            dismissButton = {
                TextButton(onClick = { confirmingSignOut = false }) { Text(stringResource(R.string.more_cancel)) }
            },
        )
    }
}

/**
 * PAR-042: a dialog's confirm button is read after its Cancel, which is first in reading order both ways
 * (left in LTR, right in RTL). TalkBack read the buttons left to right in a right-to-left dialog.
 */
private val ConfirmLast = Modifier.semantics { traversalIndex = 1f }

@Composable
private fun MoreRowItem(row: MoreRow, appearance: Appearance, language: LanguageChoice, onClick: () -> Unit) {
    val danger = row.action == MoreAction.SignOut
    val color = if (danger) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface
    val supporting: String? = when {
        // An isolate keeps the address left to right inside a right-to-left row.
        row.server != null -> BidiFormatter.getInstance().unicodeWrap(row.server, TextDirectionHeuristicsCompat.LTR)
        row.action == MoreAction.ChooseAppearance -> stringResource(appearance.label)
        row.action is MoreAction.ChooseLanguage -> stringResource(language.label)
        row.hint != null -> stringResource(row.hint)
        else -> null
    }
    ListItem(
        modifier = if (row.action == MoreAction.ChangeServer) Modifier else Modifier.clickable(onClick = onClick),
        supportingContent = supporting?.let { { Text(it) } },
        leadingContent = { Icon(painterResource(row.icon), contentDescription = null, tint = color) },
        trailingContent = if (row.action == MoreAction.ChangeServer) {
            { TextButton(onClick = onClick) { Text(stringResource(R.string.startup_change_server)) } }
        } else {
            null
        },
    ) { Text(stringResource(row.title), color = color) }
}

/** The whole row toggles, and reads as one switch to TalkBack. */
@Composable
private fun SwitchRowItem(row: MoreRow, checked: Boolean, onChange: (Boolean) -> Unit) {
    ListItem(
        modifier = Modifier.toggleable(value = checked, role = Role.Switch, onValueChange = onChange),
        supportingContent = row.hint?.let { { Text(stringResource(it)) } },
        leadingContent = { Icon(painterResource(row.icon), contentDescription = null) },
        trailingContent = { Switch(checked = checked, onCheckedChange = null) },
    ) { Text(stringResource(row.title)) }
}

@Composable
private fun <T> ChoiceDialog(
    @StringRes title: Int,
    options: List<T>,
    current: T,
    label: (T) -> Int,
    onDismiss: () -> Unit,
    onPick: (T) -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(title)) },
        text = {
            Column {
                options.forEach { option ->
                    Row(
                        Modifier.fillMaxWidth().selectable(
                            selected = option == current,
                            role = Role.RadioButton,
                            onClick = { onPick(option) },
                        ),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = option == current, onClick = null)
                        Text(stringResource(label(option)))
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.more_cancel)) } },
    )
}
