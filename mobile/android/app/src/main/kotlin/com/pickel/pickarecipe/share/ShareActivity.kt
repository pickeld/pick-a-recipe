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
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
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
 *
 * Shared photos (up to [MAX_PHOTOS]) or one PDF are uploaded the same way, read through the
 * share's URI grant, which lasts while this activity does; the staged batch then opens in the
 * app at `/import/<token>/options` on the server it was uploaded to.
 */
class ShareActivity : AppCompatActivity() {
    private val viewModel: ShareViewModel by viewModels {
        viewModelFactory {
            initializer {
                val graph = applicationContext.appGraph
                val servers = ServerStore(applicationContext.serverDataStore)
                val importer = ShareImporter(graph.authorizedClient())
                val files = FileImporter(graph.authorizedClient(), ResolverFiles(contentResolver))
                ShareViewModel(
                    shared = sharedContentOf(intent, contentResolver, packageName),
                    saved = createSavedStateHandle(),
                    session = { selectedSession(graph.sessionManager, servers) },
                    importer = { server, item, key ->
                        if (item is Shared.Link) importer.start(server, item.url, key) else files.upload(server, item)
                    },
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
                    onOpenPath = ::openPath,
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
     * PAR-068: a job's page, or a staged import's review, the way a push notification's tap
     * opens one. A running shell on [server] opens it in place; otherwise startup's checks run
     * first and then open it, and a shell on another server ignores it ([TimerTap.Held]).
     */
    private fun openPath(server: String?, path: String?) {
        val content = TimerTap.contentPath(path)
        if (server == null || content == null) return openApp()
        val open = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        startActivity(TimerTap.Held(content, server.trimEnd('/'), any = true).into(open))
        finish()
    }
}

@Composable
private fun ShareSheet(
    state: ShareState,
    onConfirm: () -> Unit,
    onRetry: () -> Unit,
    onOpenApp: () -> Unit,
    onOpenPath: (server: String?, path: String?) -> Unit,
    onClose: () -> Unit,
) {
    when (state) {
        is ShareState.Confirm -> Sheet(
            confirmTitle(state.item),
            stringResource(if (state.switchedTo == null) confirmBody(state.item) else R.string.share_confirm_switched_body),
            linkOf(state.item),
            server = state.switchedTo?.let(::serverLabel),
            note = (state.item as? Shared.Photos)?.takeIf { it.count > it.uris.size }?.let {
                pluralStringResource(R.plurals.share_photos_first_only, it.count, it.count, MAX_PHOTOS)
            },
            onClose = onClose,
        ) {
            Action(R.string.auth_cancel, onClose)
            Action(R.string.share_import, onConfirm)
        }
        is ShareState.Working -> Sheet(
            null,
            if (state.item is Shared.Link) R.string.share_working else R.string.share_reading,
            linkOf(state.item),
            progress = true,
            onClose = onClose,
        ) {
            Action(R.string.auth_cancel, onClose)
        }
        is ShareState.Started -> Sheet(R.string.share_started_title, R.string.share_started_body, linkOf(state.item), onClose = onClose) {
            Action(R.string.share_done, onClose)
            Action(R.string.share_open) { onOpenPath(state.server, state.jobId?.let { "/jobs/${Uri.encode(it)}" }) }
        }
        is ShareState.Staged -> {
            val review = "/import/${Uri.encode(state.token)}/options"
            // Nothing is saved until the review: open it at once, the sheet is only a fallback.
            LaunchedEffect(state) { onOpenPath(state.server, review) }
            Sheet(R.string.share_staged_title, R.string.share_staged_body, onClose = onClose) {
                Action(R.string.share_open) { onOpenPath(state.server, review) }
            }
        }
        is ShareState.Failed -> {
            val (title, body) = problemText(state.problem)
            Sheet(title, body, onClose = onClose) { Action(R.string.share_done, onClose) }
        }
        ShareState.NoLink -> Sheet(R.string.share_no_link_title, R.string.share_no_link_body, onClose = onClose) {
            Action(R.string.share_done, onClose)
        }
        ShareState.SignedOut -> Sheet(R.string.share_signed_out_title, R.string.share_signed_out_body, onClose = onClose) {
            Action(R.string.auth_cancel, onClose)
            Action(R.string.share_open_to_sign_in, onOpenApp)
        }
        is ShareState.Unreachable -> Sheet(R.string.share_unreachable_title, R.string.share_unreachable_body, linkOf(state.item), onClose = onClose) {
            Action(R.string.auth_cancel, onClose)
            Action(R.string.startup_retry, onRetry)
        }
        is ShareState.Busy -> Sheet(R.string.share_busy_title, R.string.share_busy_body, linkOf(state.item), onClose = onClose) {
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

private fun linkOf(item: Shared): String? = (item as? Shared.Link)?.url

@Composable
private fun confirmTitle(item: Shared): String = when (item) {
    is Shared.Photos -> pluralStringResource(R.plurals.share_confirm_photos_title, item.uris.size, item.uris.size)
    is Shared.Pdf -> stringResource(R.string.share_confirm_pdf_title)
    else -> stringResource(R.string.share_confirm_title)
}

@StringRes
private fun confirmBody(item: Shared): Int = when (item) {
    is Shared.Photos -> R.string.share_confirm_photos_body
    is Shared.Pdf -> R.string.share_confirm_pdf_body
    else -> R.string.share_confirm_body
}

/** The sheet's title and body for a file that was not imported. */
internal fun problemText(problem: FileProblem): Pair<Int, Int> = when (problem) {
    FileProblem.TooLarge -> R.string.share_too_large_title to R.string.share_too_large_body
    FileProblem.NothingFound -> R.string.share_nothing_found_title to R.string.share_nothing_found_body
    FileProblem.Unsupported -> R.string.share_unsupported_title to R.string.share_unsupported_body
    FileProblem.Unreadable -> R.string.share_unreadable_title to R.string.share_unreadable_body
    FileProblem.Refused -> R.string.share_refused_file_title to R.string.share_refused_file_body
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
) = Sheet(title?.let { stringResource(it) }, stringResource(body), url, server, null, progress, onClose, actions)

@Composable
private fun Sheet(
    title: String?,
    body: String,
    url: String? = null,
    server: String? = null,
    note: String? = null,
    progress: Boolean = false,
    onClose: () -> Unit,
    actions: @Composable () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onClose,
        title = title?.let { { Text(it) } },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(body)
                note?.let { Text(it) }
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
