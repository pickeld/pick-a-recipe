package com.pickel.pickarecipe.share

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.ServiceCompat
import androidx.core.net.toUri
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.locale.AppLocales
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.serverDataStore
import java.io.IOException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch

/**
 * Runs a shared video's upload in a foreground service of type `dataSync`, so Android does not
 * kill a long upload once the sheet is gone or the process is cached. [ShareActivity] starts it
 * on the user's tap, while the sheet is in front, with the server, the share's
 * `Idempotency-Key` (bound to the account by [ShareViewModel]) and the video; [VideoImporter]
 * does the upload as before, preflight and one-shot body included. A Retry after Busy passes
 * what is left of the server's `Retry-After`, and the service waits it out after its start, so
 * the start always happens on the tap. [VideoUploads] carries the progress and the outcome to a
 * sheet that is still open.
 *
 * The URI grant: the share granted read access to [ShareActivity] for as long as it lives. The
 * start intent carries the uri in its ClipData with [Intent.FLAG_GRANT_READ_URI_PERMISSION], and
 * for `startService`/`startForegroundService` Android grants that to the service's start
 * itself (ActivityManager ties it to the ServiceRecord's delivered start), held until the
 * service stops or `stopSelf(startId)` covers that start. That holds within our own uid too: a
 * uri grant counts its owners, so the activity's end drops only the activity's. So the service
 * stops only once no upload runs, through [stopSelfResult] with the newest start id, and the
 * sheet may close mid-upload.
 *
 * The notification shows the bar (determinate while bytes go out, indeterminate before and
 * while the server checks the video) with Cancel. At the end it goes, and unless a sheet for
 * that share is in sight ([VideoUploads.inSight]), [UploadNotices] posts the outcome. Without
 * `POST_NOTIFICATIONS` on 13+ the service still runs, its notification just hidden; the sheet
 * stays the place for the outcome.
 *
 * `START_NOT_STICKY`: if the process dies, nothing restarts by itself, since the share's grant
 * died with it. Sharing the video again mints a new key, so if the server had queued the first
 * upload before the answer was lost, the second share queues another job.
 *
 * Android 15 caps `dataSync` at 6 hours per 24 and then calls [onTimeout]: every upload stops
 * and ends as [FileProblem.VideoUploadStopped]. A start past the cap fails the same way.
 *
 * The network: while an upload runs, [NetworkWatch] follows the default network. When it goes
 * and none takes its place within [NetworkLoss.GRACE_MILLIS] (airplane mode), every upload's
 * call is dropped and ends as [ShareOutcome.Unreachable] with Retry and the same key, instead of
 * waiting out the read timeout. A switch to mobile data goes on, and drops the importers' idle
 * connections ([VideoImporter.networkChanged]) so the next call connects on the new default.
 * Each Unreachable is logged with the default network's transports. Being foreground also keeps the
 * network: Android blocks a cached app's network a few seconds after Home, not a foreground
 * service's, and the preflight GET and the POST both run here, never in the sheet.
 */
class VideoUploadService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    /** Running uploads, by key, with what their notification shows. Main thread only. */
    private val running = LinkedHashMap<String, UploadBar>()
    private val importers = HashMap<String, VideoImporter>()
    private val network by lazy {
        NetworkWatch(this, onSwitch = { importers.values.forEach(VideoImporter::networkChanged) }) {
            importers.values.forEach(VideoImporter::dropConnection)
        }
    }
    private var foreground: String? = null
    private var timedOut = false

    /**
     * This service in the app's language, resolved once per upload in [start]: below API 33
     * [AppLocales.localized] reads AppCompat's locale file, and the progress notification is
     * rebuilt on the main thread for every new percent.
     */
    private var text: Context? = null

    /** The newest start delivered, so [finish] never stops the service over a start still queued. */
    private var lastStartId = 0

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStartId = startId
        val key = intent?.getStringExtra(EXTRA_KEY)
        when {
            key == null -> Unit
            intent.action == ACTION_CANCEL -> VideoUploads.cancel(key)
            intent.action == ACTION_UPLOAD -> start(intent, key)
        }
        if (running.isEmpty()) finish()
        return START_NOT_STICKY
    }

    private fun start(intent: Intent, key: String) {
        val server = intent.getStringExtra(EXTRA_SERVER)
        val uri = intent.clipData?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.uri
        if (key in running) return
        if (server == null || uri == null) return VideoUploads.ended(key, ShareOutcome.Failed(FileProblem.VideoUnreadable))
        running[key] = UploadBar.Preparing
        text = AppLocales.localized(this)
        if (!enterForeground(key)) {
            running.remove(key)
            VideoUploads.ended(key, ShareOutcome.Failed(FileProblem.VideoUploadStopped))
            return
        }
        val first = intent.getLongExtra(EXTRA_WAIT, 0)
        val video = Shared.Video(
            uri.toString(),
            intent.getStringExtra(EXTRA_TEXT),
            intent.getStringExtra(EXTRA_TITLE),
            intent.getLongExtra(EXTRA_SIZE, -1).takeIf { it >= 0 },
        )
        val graph = applicationContext.appGraph
        val importer = VideoImporter(graph.authorizedClient(), ResolverFiles(contentResolver))
        importers[key] = importer
        network.start()
        val job = scope.launch {
            var outcome: ShareOutcome? = null
            try {
                outcome = coroutineScope {
                    val bar = launch {
                        importer.progress.collect {
                            VideoUploads.progress(key, it)
                            // Only a new percent is posted again: Android drops a fast stream of updates.
                            uploadBar(it).takeIf { new -> new != running[key] }?.let { new -> show(key, new) }
                        }
                    }
                    val account = boundAccount()
                    uploadWithWaits(
                        upload = { importer.upload(server, video, key) },
                        stillBound = { account != null && boundAccount() == account },
                        first = first,
                    ).also { bar.cancel() }
                }
            } finally {
                ended(key, server, outcome ?: ShareOutcome.Failed(FileProblem.VideoUploadStopped).takeIf { timedOut })
            }
        }
        VideoUploads.started(key, job)
    }

    /** The account the share's key is bound to, as [ShareViewModel] checked it just before the start. */
    private suspend fun boundAccount(): String? = try {
        val graph = applicationContext.appGraph
        selectedSession(graph.sessionManager, ServerStore(applicationContext.serverDataStore))?.let(::shareAccount)
    } catch (e: IOException) {
        null
    }

    private fun enterForeground(key: String): Boolean = try {
        ServiceCompat.startForeground(this, uploadProgressId(key), notification(key), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        foreground = key
        true
    } catch (e: IllegalStateException) {
        // ForegroundServiceStartNotAllowedException: Android 15's dataSync time is used up.
        false
    } catch (e: SecurityException) {
        false
    }

    private fun show(key: String, bar: UploadBar) {
        if (key !in running) return
        running[key] = bar
        try {
            NotificationManagerCompat.from(this).notify(uploadProgressId(key), notification(key))
        } catch (e: SecurityException) {
            // No POST_NOTIFICATIONS: the foreground notification stays hidden, the upload goes on.
        }
    }

    private fun ended(key: String, server: String, outcome: ShareOutcome?) {
        running.remove(key) ?: return
        importers.remove(key)?.release()
        if (outcome == ShareOutcome.Unreachable) AppLog.w(TAG, "video upload ended unreachable; default network: ${network.describe()}")
        VideoUploads.ended(key, outcome)
        if (outcome != null && !VideoUploads.inSight(key)) noticeOf(outcome, server)?.let { UploadNotices.show(this, key, it) }
        val next = running.keys.firstOrNull()
        if (next == null) return finish()
        // The foreground notification can't be cancelled: another upload's takes its place first.
        if (foreground == key) enterForeground(next)
        NotificationManagerCompat.from(this).cancel(uploadProgressId(key))
    }

    private fun notification(key: String): Notification {
        val text = this.text ?: AppLocales.localized(this).also { this.text = it }
        UploadNotices.ensureChannel(this, text)
        val bar = running[key] ?: UploadBar.Preparing
        val cancel = PendingIntent.getService(
            this,
            uploadProgressId(key),
            Intent(this, VideoUploadService::class.java).setAction(ACTION_CANCEL).putExtra(EXTRA_KEY, key),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(this, UploadNotices.CHANNEL)
            .setSmallIcon(R.drawable.ic_notification_job)
            .setContentTitle(text.getString(R.string.share_upload_progress_title))
            .setContentText((bar as? UploadBar.Checking)?.let { text.getString(R.string.share_upload_checking) })
            .setProgress(100, (bar as? UploadBar.Sending)?.percent ?: 0, bar !is UploadBar.Sending)
            .setCategory(NotificationCompat.CATEGORY_PROGRESS)
            .setOngoing(true)
            .setSilent(true)
            .setOnlyAlertOnce(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .addAction(0, text.getString(R.string.auth_cancel), cancel)
            .build()
    }

    /** Android 15+: the day's dataSync time ran out. Stop every upload now; each reports [FileProblem.VideoUploadStopped]. */
    override fun onTimeout(startId: Int, fgsType: Int) {
        timedOut = true
        running.keys.toList().forEach(VideoUploads::cancel)
        if (running.isEmpty()) finish()
    }

    private fun finish() {
        network.stop()
        foreground = null
        timedOut = false
        text = null
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        // Not the plain stopSelf(): another share's start may already be queued, and stopping
        // over it would drop that start's URI grant and cancel its upload before it begins.
        // With a newer start pending this keeps the service, whose onStartCommand goes on.
        stopSelfResult(lastStartId)
    }

    override fun onDestroy() {
        network.stop()
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        private const val TAG = "Share"
        private const val ACTION_UPLOAD = "com.pickel.pickarecipe.share.UPLOAD_VIDEO"
        private const val ACTION_CANCEL = "com.pickel.pickarecipe.share.CANCEL_VIDEO"
        private const val EXTRA_KEY = "key"
        private const val EXTRA_SERVER = "server"
        private const val EXTRA_TEXT = "text"
        private const val EXTRA_TITLE = "title"
        private const val EXTRA_SIZE = "size"
        private const val EXTRA_WAIT = "wait"

        /** The start intent: the uri travels in ClipData with the read grant, which moves to the service (see the class). */
        internal fun upload(context: Context, server: String, video: Shared.Video, key: String, waitMillis: Long = 0): Intent =
            Intent(context, VideoUploadService::class.java)
                .setAction(ACTION_UPLOAD)
                .putExtra(EXTRA_KEY, key)
                .putExtra(EXTRA_SERVER, server)
                .putExtra(EXTRA_TEXT, video.text)
                .putExtra(EXTRA_TITLE, video.title)
                .putExtra(EXTRA_SIZE, video.size ?: -1L)
                .putExtra(EXTRA_WAIT, waitMillis)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                .apply { clipData = ClipData.newRawUri(null, video.uri.toUri()) }
    }
}
