package com.pickel.pickarecipe.share

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.annotation.StringRes
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.createSavedStateHandle
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.main.MainActivity
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.serverDataStore
import com.pickel.pickarecipe.timers.TimerTap
import com.pickel.pickarecipe.ui.theme.PickARecipeTheme

/**
 * P2-5: the `ACTION_SEND` target. A translucent sheet over the sharing app
 * that shows the link and, once the user taps Import, starts the import in
 * this process with the app's own session. It never loads a WebView. It replaces the PWA share target inside the app.
 */
class ShareActivity : AppCompatActivity() {
    private val viewModel: ShareViewModel by viewModels {
        viewModelFactory {
            initializer {
                val graph = applicationContext.appGraph
                val servers = ServerStore(applicationContext.serverDataStore)
                val importer = ShareImporter(graph.authorizedClient())
                ShareViewModel(
                    link = sharedLinkOf(intent),
                    saved = createSavedStateHandle(),
                    session = { selectedSession(graph.sessionManager, servers) },
                    importer = importer::start,
                )
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            PickARecipeTheme {
                val state by viewModel.state.collectAsStateWithLifecycle()
                ShareSheet(
                    state,
                    onConfirm = viewModel::confirm,
                    onRetry = viewModel::retry,
                    onOpenApp = ::openApp,
                    onOpenJob = ::openJob,
                    onClose = ::finish,
                )
            }
        }
    }

    /** As the launcher icon does: brings a running app to the front instead of starting a second one. */
    private fun openApp() {
        packageManager.getLaunchIntentForPackage(packageName)?.let(::startActivity)
        finish()
    }

    /**
     * PAR-068: the job's page, the way a push notification's tap opens one. A running shell on
     * [server] opens it in place; otherwise startup's checks run first and then open it, and a
     * shell on another server ignores it ([TimerTap.Held]).
     */
    private fun openJob(server: String?, jobId: String?) {
        val path = jobId?.let { TimerTap.contentPath("/jobs/${Uri.encode(it)}") }
        if (server == null || path == null) return openApp()
        val open = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        startActivity(TimerTap.Held(path, server.trimEnd('/'), any = true).into(open))
        finish()
    }
}

@Composable
private fun ShareSheet(
    state: ShareState,
    onConfirm: () -> Unit,
    onRetry: () -> Unit,
    onOpenApp: () -> Unit,
    onOpenJob: (server: String?, jobId: String?) -> Unit,
    onClose: () -> Unit,
) {
    when (state) {
        is ShareState.Confirm -> Sheet(
            R.string.share_confirm_title,
            if (state.switchedTo == null) R.string.share_confirm_body else R.string.share_confirm_switched_body,
            state.url,
            server = state.switchedTo?.let(::serverLabel),
            onClose = onClose,
        ) {
            Action(R.string.auth_cancel, onClose)
            Action(R.string.share_import, onConfirm)
        }
        is ShareState.Working -> Sheet(null, R.string.share_working, state.url, progress = true, onClose = onClose) {
            Action(R.string.auth_cancel, onClose)
        }
        is ShareState.Started -> Sheet(R.string.share_started_title, R.string.share_started_body, state.url, onClose = onClose) {
            Action(R.string.share_done, onClose)
            Action(R.string.share_open) { onOpenJob(state.server, state.jobId) }
        }
        ShareState.NoLink -> Sheet(R.string.share_no_link_title, R.string.share_no_link_body, onClose = onClose) {
            Action(R.string.share_done, onClose)
        }
        ShareState.SignedOut -> Sheet(R.string.share_signed_out_title, R.string.share_signed_out_body, onClose = onClose) {
            Action(R.string.auth_cancel, onClose)
            Action(R.string.share_open_to_sign_in, onOpenApp)
        }
        is ShareState.Unreachable -> Sheet(R.string.share_unreachable_title, R.string.share_unreachable_body, state.url, onClose = onClose) {
            Action(R.string.auth_cancel, onClose)
            Action(R.string.startup_retry, onRetry)
        }
        is ShareState.Busy -> Sheet(R.string.share_busy_title, R.string.share_busy_body, state.url, onClose = onClose) {
            Action(R.string.auth_cancel, onClose)
            Action(R.string.startup_retry, onRetry)
        }
        ShareState.Refused -> Sheet(R.string.share_refused_title, R.string.share_refused_body, onClose = onClose) {
            Action(R.string.share_done, onClose)
        }
        ShareState.StorageFailed -> Sheet(R.string.auth_storage_title, R.string.auth_storage_body, onClose = onClose) {
            Action(R.string.auth_cancel, onClose)
            Action(R.string.startup_retry, onRetry)
        }
    }
}

@Composable
private fun Sheet(
    @StringRes title: Int?,
    @StringRes body: Int,
    url: String? = null,
    server: String? = null,
    progress: Boolean = false,
    onClose: () -> Unit,
    actions: @Composable () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onClose,
        title = title?.let { { Text(stringResource(it)) } },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(stringResource(body))
                server?.let {
                    Text(it, style = MaterialTheme.typography.titleSmall.copy(textDirection = TextDirection.Ltr))
                }
                // Links read left to right even when the layout is right to left.
                url?.let {
                    Text(
                        it,
                        style = MaterialTheme.typography.bodySmall.copy(textDirection = TextDirection.Ltr),
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                if (progress) LinearProgressIndicator(Modifier.fillMaxWidth())
            }
        },
        confirmButton = actions,
    )
}

@Composable
private fun Action(@StringRes label: Int, onClick: () -> Unit) {
    TextButton(onClick) { Text(stringResource(label)) }
}

/** The server as the sheet names it: host, port and path, without the scheme. */
internal fun serverLabel(server: String): String = server.substringAfter("://").trimEnd('/')
