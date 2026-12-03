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
import androidx.compose.foundation.selection.selectable
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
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
import androidx.core.text.BidiFormatter
import androidx.core.text.TextDirectionHeuristicsCompat
import androidx.fragment.app.Fragment
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.nav.MoreScreenFactory
import com.pickel.pickarecipe.nav.ShellHost
import com.pickel.pickarecipe.ui.theme.PickARecipeTheme

/** The native More tab. */
class MoreFragment : Fragment() {
    private var shellHost: ShellHost? = null

    /** After the system recreates the fragment, the host is its parent or activity. */
    private val shell get() = shellHost ?: (parentFragment as? ShellHost) ?: (activity as? ShellHost)

    class Factory(private val server: String) : MoreScreenFactory {
        override fun create(host: ShellHost): Fragment = MoreFragment().apply {
            arguments = Bundle().apply { putString(ARG_SERVER, server) }
            shellHost = host
        }
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?) =
        ComposeView(requireContext()).apply {
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnViewTreeLifecycleDestroyed)
            val rows = moreRows(requireArguments().getString(ARG_SERVER).orEmpty(), Build.VERSION.SDK_INT)
            val store = AppearanceStore(requireContext())
            setContent {
                var appearance by remember { mutableStateOf(store.read()) }
                PickARecipeTheme(darkTheme = appearance.isDark(isSystemInDarkTheme())) {
                    MoreList(
                        rows = rows,
                        appearance = appearance,
                        onAppearance = {
                            appearance = it
                            store.write(it)
                        },
                        onAction = ::perform,
                    )
                }
            }
        }

    private fun perform(action: MoreAction) {
        when (action) {
            is MoreAction.OpenPath -> shell?.openPath(action.path)
            MoreAction.ChangeServer -> shell?.changeServer()
            MoreAction.SignOut -> shell?.signOut()
            is MoreAction.ChooseLanguage -> openLanguageSettings(action.perApp)
            MoreAction.ChooseAppearance -> Unit
        }
    }

    private fun openLanguageSettings(perApp: Boolean) {
        val context = requireContext()
        val intent = if (perApp && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            Intent(Settings.ACTION_APP_LOCALE_SETTINGS, Uri.fromParts("package", context.packageName, null))
        } else {
            Intent(Settings.ACTION_LOCALE_SETTINGS)
        }
        try {
            startActivity(intent)
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(context, R.string.more_language_unavailable, Toast.LENGTH_LONG).show()
        }
    }

    private companion object {
        const val ARG_SERVER = "server"
    }
}

@Composable
private fun MoreList(
    rows: List<MoreRow>,
    appearance: Appearance,
    onAppearance: (Appearance) -> Unit,
    onAction: (MoreAction) -> Unit,
) {
    var choosingAppearance by remember { mutableStateOf(false) }
    var confirmingSignOut by remember { mutableStateOf(false) }
    Surface(Modifier.fillMaxSize()) {
        LazyColumn(contentPadding = WindowInsets.safeDrawing.asPaddingValues()) {
            items(rows, key = { it.title }) { row ->
                MoreRowItem(row, appearance) {
                    when (row.action) {
                        MoreAction.ChooseAppearance -> choosingAppearance = true
                        MoreAction.SignOut -> confirmingSignOut = true
                        else -> onAction(row.action)
                    }
                }
            }
        }
    }
    if (choosingAppearance) {
        AppearanceDialog(appearance, onDismiss = { choosingAppearance = false }) {
            choosingAppearance = false
            onAppearance(it)
        }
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
                }) { Text(stringResource(R.string.more_sign_out)) }
            },
            dismissButton = {
                TextButton(onClick = { confirmingSignOut = false }) { Text(stringResource(R.string.more_cancel)) }
            },
        )
    }
}

@Composable
private fun MoreRowItem(row: MoreRow, appearance: Appearance, onClick: () -> Unit) {
    val danger = row.action == MoreAction.SignOut
    val color = if (danger) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface
    val supporting: String? = when {
        // An isolate keeps the address left to right inside a right-to-left row.
        row.server != null -> BidiFormatter.getInstance().unicodeWrap(row.server, TextDirectionHeuristicsCompat.LTR)
        row.action == MoreAction.ChooseAppearance -> stringResource(appearance.label)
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

@Composable
private fun AppearanceDialog(current: Appearance, onDismiss: () -> Unit, onPick: (Appearance) -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.more_appearance)) },
        text = {
            Column {
                Appearance.entries.forEach { option ->
                    Row(
                        Modifier.fillMaxWidth().selectable(
                            selected = option == current,
                            role = Role.RadioButton,
                            onClick = { onPick(option) },
                        ),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = option == current, onClick = null)
                        Text(stringResource(option.label))
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.more_cancel)) } },
    )
}
