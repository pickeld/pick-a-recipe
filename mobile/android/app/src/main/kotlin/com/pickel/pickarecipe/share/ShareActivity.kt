package com.pickel.pickarecipe.share

import android.app.ActivityManager
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.text.BidiFormatter
import android.text.format.Formatter
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.annotation.StringRes
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.DialogProperties
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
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
import kotlinx.coroutines.launch

private const val STATE_LISTED = "com.pickel.pickarecipe.share.LISTED"

/**
 * P2-5: the `ACTION_SEND` target. A translucent sheet over the sharing app
 * that shows the link and, once the user taps Import, starts the import in
 * this process with the app's own session. It never loads a WebView. It replaces the PWA share target inside the app.
 *
 * Shared photos (up to [MAX_PHOTOS]) or one PDF are uploaded the same way, read through the
 * share's URI grant, which lasts while this activity does; the staged batch then opens in the
 * app at `/import/<token>/options` on the server it was uploaded to. One shared video is
 * uploaded to `POST /api/jobs/upload` and queues a job, which Open shows as a link's does.
 */
class ShareActivity : AppCompatActivity() {
    private val viewModel: ShareViewModel by viewModels {
        viewModelFactory {
            initializer {
                val graph = applicationContext.appGraph
                val servers = ServerStore(applicationContext.serverDataStore)
                val importer = ShareImporter(graph.authorizedClient())
                val files = FileImporter(graph.authorizedClient(), ResolverFiles(contentResolver))
                val videos = VideoImporter(graph.authorizedClient(), ResolverFiles(contentResolver))
                ShareViewModel(
                    shared = sharedContentOf(intent, this@ShareActivity),
                    saved = createSavedStateHandle(),
                    session = { selectedSession(graph.sessionManager, servers) },
                    importer = { server, item, key ->
                        when (item) {
                            is Shared.Link -> importer.start(server, item.url, key)
                            is Shared.Video -> videos.upload(server, item, key)
                            else -> files.upload(server, item)
                        }
                    },
                    progress = videos.progress,
                )
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        listed = savedInstanceState?.getBoolean(STATE_LISTED) ?: false
        watchUpload()
        setContent {
            PickARecipeTheme {
                val state by viewModel.state.collectAsStateWithLifecycle()
                val progress by viewModel.progress.collectAsStateWithLifecycle()
                ShareSheet(
                    state,
                    progress,
                    onConfirm = viewModel::confirm,
                    onRetry = viewModel::retry,
                    onOpenApp = ::openApp,
                    onOpenPath = ::openPath,
                    onClose = ::finish,
                )
            }
        }
    }

    /**
     * This sheet listed its task in Recents. The flag lives on the system's task record, past this
     * process, so it is saved: once no upload runs, the sheet being seen lists it no longer.
     */
    private var listed = false

    override fun onStart() {
        super.onStart()
        viewModel.shareKey?.let { UploadNotices.cancel(this, it) }
        if (listed && !holdsOpen(viewModel.state.value)) showInRecents(false)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putBoolean(STATE_LISTED, listed)
    }

    /**
     * The sheet's task is left out of Recents, so Home during a video upload would leave no way
     * back to it: while one runs the task is listed, and an upload that ends out of sight posts
     * a notice that carries the outcome itself ([uploadEnd]). When no notice can be seen, the
     * task stays listed until the sheet is. Collected while stopped too, unlike the sheet's own
     * state. The process may still be killed while cached during a long upload; running it in
     * a foreground service is a planned follow-up.
     */
    private fun watchUpload() = lifecycleScope.launch {
        var before: ShareState? = null
        viewModel.state.collect { now ->
            val was = before
            before = now
            if (was == null || holdsOpen(was) == holdsOpen(now)) return@collect
            if (holdsOpen(now)) return@collect showInRecents(true)
            val visible = lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)
            val key = viewModel.shareKey
            when (val end = uploadEnd(was, now, visible, key != null && UploadNotices.canShow(this@ShareActivity))) {
                is UploadEnd.Notify -> {
                    UploadNotices.show(this@ShareActivity, key ?: return@collect, end.notice)
                    if (!end.keepListed) showInRecents(false)
                }
                UploadEnd.KeepListed -> Unit // listed until onStart sees the sheet
                null -> showInRecents(false)
            }
        }
    }

    /** Only in a task this sheet roots: inside the sharing app's task (no NEW_TASK) it is not ours to change. */
    private fun showInRecents(show: Boolean) {
        try {
            getSystemService(ActivityManager::class.java).appTasks
                .firstOrNull { it.taskInfo?.taskId == taskId && it.taskInfo?.baseActivity?.className == ShareActivity::class.java.name }
                ?.let {
                    it.setExcludeFromRecents(!show)
                    listed = show
                }
        } catch (e: IllegalArgumentException) {
            // The task is already gone.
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
    progress: Float?,
    onConfirm: () -> Unit,
    onRetry: () -> Unit,
    onOpenApp: () -> Unit,
    onOpenPath: (server: String?, path: String?) -> Unit,
    onClose: () -> Unit,
) {
    when (state) {
        is ShareState.Confirm -> Sheet(
            confirmTitle(state.item),
            if (state.switchedTo == null) confirmBody(state.item) else stringResource(R.string.share_confirm_switched_body),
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
            stringResource(
                when (state.item) {
                    is Shared.Link -> R.string.share_working
                    is Shared.Video -> R.string.share_uploading
                    else -> R.string.share_reading
                },
            ),
            linkOf(state.item),
            progress = true,
            // Only a video's upload reports its bytes; past the last one the server is still checking it.
            fraction = progress?.takeIf { state.item is Shared.Video && it < 1f },
            dismissible = !holdsOpen(state),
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
    is Shared.Video -> stringResource(R.string.share_confirm_video_title)
    else -> stringResource(R.string.share_confirm_title)
}

@Composable
private fun confirmBody(item: Shared): String = when (item) {
    is Shared.Photos -> stringResource(R.string.share_confirm_photos_body)
    is Shared.Pdf -> stringResource(R.string.share_confirm_pdf_body)
    is Shared.Video -> item.size?.let {
        val size = Formatter.formatShortFileSize(LocalContext.current, it)
        // Kept whole and left to right inside a Hebrew sentence.
        stringResource(R.string.share_confirm_video_body_size, BidiFormatter.getInstance(isRtl()).unicodeWrap(size))
    } ?: stringResource(R.string.share_confirm_video_body)
    else -> stringResource(R.string.share_confirm_body)
}

/** The sheet's title and body for a file that was not imported. */
internal fun problemText(problem: FileProblem): Pair<Int, Int> = when (problem) {
    FileProblem.TooLarge -> R.string.share_too_large_title to R.string.share_too_large_body
    FileProblem.NothingFound -> R.string.share_nothing_found_title to R.string.share_nothing_found_body
    FileProblem.Unsupported -> R.string.share_unsupported_title to R.string.share_unsupported_body
    FileProblem.Unreadable -> R.string.share_unreadable_title to R.string.share_unreadable_body
    FileProblem.Refused -> R.string.share_refused_file_title to R.string.share_refused_file_body
    FileProblem.VideoTooLarge -> R.string.share_too_large_title to R.string.share_video_too_large_body
    FileProblem.VideoTooLong -> R.string.share_video_too_long_title to R.string.share_video_too_long_body
    FileProblem.VideoUnsupported -> R.string.share_unsupported_title to R.string.share_video_unsupported_body
    FileProblem.VideoUnreadable -> R.string.share_video_unreadable_title to R.string.share_video_unreadable_body
    FileProblem.TooManyUploads -> R.string.share_too_many_uploads_title to R.string.share_too_many_uploads_body
    FileProblem.ServerFull -> R.string.share_server_full_title to R.string.share_server_full_body
    FileProblem.VideoUploadTooSlow -> R.string.share_video_too_slow_title to R.string.share_video_too_slow_body
    FileProblem.ProxyTooLarge -> R.string.share_too_large_title to R.string.share_proxy_too_large_body
    FileProblem.VideoUploadOutlivedToken -> R.string.share_video_too_slow_title to R.string.share_video_outlived_token_body
}

/**
 * A video upload can run for many minutes, so a stray tap outside the sheet or a back press
 * must not throw it away: only its Cancel button stops it.
 */
internal fun holdsOpen(state: ShareState): Boolean = state is ShareState.Working && state.item is Shared.Video

@Composable
private fun Sheet(
    @StringRes title: Int?,
    @StringRes body: Int,
    url: String? = null,
    server: String? = null,
    progress: Boolean = false,
    onClose: () -> Unit,
    actions: @Composable () -> Unit,
) = Sheet(title?.let { stringResource(it) }, stringResource(body), url, server, null, progress, null, onClose = onClose, actions = actions)

/** [fraction], when set, makes the [progress] bar show how far it has come. Unless [dismissible], only an action closes it. */
@Composable
private fun Sheet(
    title: String?,
    body: String,
    url: String? = null,
    server: String? = null,
    note: String? = null,
    progress: Boolean = false,
    fraction: Float? = null,
    dismissible: Boolean = true,
    onClose: () -> Unit,
    actions: @Composable () -> Unit,
) {
    AlertDialog(
        onDismissRequest = { if (dismissible) onClose() },
        properties = DialogProperties(dismissOnBackPress = dismissible, dismissOnClickOutside = dismissible),
        title = title?.let { { Text(it, style = LocalTextStyle.current.copy(textDirection = sheetDirection())) } },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text(body, style = LocalTextStyle.current.copy(textDirection = sheetDirection()))
                note?.let { Text(it, style = LocalTextStyle.current.copy(textDirection = sheetDirection())) }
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
                when {
                    !progress -> Unit
                    fraction != null -> LinearProgressIndicator({ fraction }, Modifier.fillMaxWidth())
                    else -> LinearProgressIndicator(Modifier.fillMaxWidth())
                }
            }
        },
        confirmButton = actions,
    )
}

@Composable
private fun isRtl() = LocalLayoutDirection.current == LayoutDirection.Rtl

/**
 * The layout's direction, not the text's first letter: a Hebrew sentence that starts with
 * "Pick-a-Recipe" would otherwise be laid out left to right and read out of order.
 */
@Composable
private fun sheetDirection() = if (isRtl()) TextDirection.Rtl else TextDirection.Content

@Composable
private fun Action(@StringRes label: Int, onClick: () -> Unit) {
    TextButton(onClick) { Text(stringResource(label)) }
}

/** The server as the sheet names it: host, port and path, without the scheme. */
internal fun serverLabel(server: String): String = server.substringAfter("://").trimEnd('/')
