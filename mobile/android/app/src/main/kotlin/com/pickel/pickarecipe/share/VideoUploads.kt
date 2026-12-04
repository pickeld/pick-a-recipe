package com.pickel.pickarecipe.share

import android.content.Context
import androidx.core.content.ContextCompat
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArraySet
import kotlinx.coroutines.Job
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update

/** One video upload that [VideoUploadService] runs, by its share's `Idempotency-Key`. */
internal sealed interface VideoUpload {
    /** [progress] is the share of the file written, null before the body starts. */
    data class Running(val progress: Float? = null) : VideoUpload

    data class Ended(val outcome: ShareOutcome) : VideoUpload
}

/**
 * The process-wide record of the video uploads [VideoUploadService] runs, so a sheet can watch
 * one it started and go away without stopping it. Keyed by the share's `Idempotency-Key`: one
 * upload per share, and two shares at once each keep their own.
 */
internal object VideoUploads {
    private val uploads = MutableStateFlow<Map<String, VideoUpload>>(emptyMap())
    private val jobs = ConcurrentHashMap<String, Job>()

    /** Cancelled between the start and the service's first look at it. */
    private val early = ConcurrentHashMap.newKeySet<String>()
    private val sheets = CopyOnWriteArraySet<() -> String?>()
    private val stopped = MutableSharedFlow<String>(extraBufferCapacity = 8)

    /** Keys whose upload was cancelled (Cancel in the sheet or in the notification): their sheet closes. */
    val cancelled: SharedFlow<String> = stopped.asSharedFlow()

    /** The running upload's progress for the share [key] names when read; null when none runs. */
    fun progressOf(key: () -> String?): Flow<Float?> =
        uploads.map { all -> key()?.let { (all[it] as? VideoUpload.Running)?.progress } }

    /**
     * Hands the upload to [VideoUploadService] and waits for its outcome. Called on the user's
     * tap, while the sheet is in front, so the foreground service may start. Leaving the wait
     * (the sheet closed) does not stop the upload: only [cancel] does. A cancelled upload never
     * answers; its sheet closes on [cancelled]. [waitMillis] is what is left of the server's last
     * `Retry-After`: the service waits it out, so the start itself is never put off.
     */
    suspend fun run(context: Context, server: String, video: Shared.Video, key: String, waitMillis: Long = 0): ShareOutcome {
        uploads.update { it + (key to VideoUpload.Running()) }
        try {
            ContextCompat.startForegroundService(context, VideoUploadService.upload(context, server, video, key, waitMillis))
        } catch (e: IllegalStateException) {
            // ForegroundServiceStartNotAllowedException (API 31+): the app was not in front after all.
            uploads.update { it - key }
            return ShareOutcome.Failed(FileProblem.VideoUploadStopped)
        } catch (e: SecurityException) {
            // The share's read grant can't be passed on to the service (Android checks it on the start):
            // a grant this sheet holds but may not grant further, as `am start --grant-read-uri-permission` gives.
            uploads.update { it - key }
            return ShareOutcome.Failed(FileProblem.Unreadable)
        }
        val end = uploads.map { it[key] }.first { it !is VideoUpload.Running } as? VideoUpload.Ended
        uploads.update { if (it[key] is VideoUpload.Ended) it - key else it }
        return end?.outcome ?: awaitCancellation()
    }

    fun cancel(key: String) {
        val job = jobs[key]
        if (job != null) return job.cancel()
        if (uploads.value[key] is VideoUpload.Running) early.add(key)
    }

    /** A sheet in sight reports the outcome itself; [key] reads its share's key, which the first tap mints. */
    fun sheetShown(key: () -> String?) = sheets.add(key)

    fun sheetHidden(key: () -> String?) = sheets.remove(key)

    fun inSight(key: String): Boolean = sheets.any { it() == key }

    internal fun started(key: String, job: Job) {
        jobs[key] = job
        if (early.remove(key)) job.cancel()
    }

    internal fun progress(key: String, progress: Float?) =
        uploads.update { all -> if (all[key] is VideoUpload.Running) all + (key to VideoUpload.Running(progress)) else all }

    /** [outcome] null: cancelled. */
    internal fun ended(key: String, outcome: ShareOutcome?) {
        jobs.remove(key)
        if (outcome != null) {
            uploads.update { it + (key to VideoUpload.Ended(outcome)) }
        } else {
            uploads.update { it - key }
            stopped.tryEmit(key)
        }
    }
}

/**
 * [upload] again after a short `Retry-After`, as the sheet did when the upload ran in it
 * ([ShareViewModel.AUTO_WAIT_MILLIS], at most [ShareViewModel.AUTO_WAITS] times): a sheet
 * closed by then could not ask again. Before each repeat [stillBound] checks that the share's
 * account is still the one in use; if not, it ends as `Busy(0)`, and the sheet's Retry sends
 * the user back to Confirm. [first] is a wait left over from the sheet's last try (its Retry
 * after Busy), waited out and checked the same way before the first upload. [wait] is [delay]
 * outside tests.
 *
 * Every repeat sends the whole file again, so they are bounded in time too: none starts past
 * [AUTO_WAIT_TOTAL_MILLIS] after the first upload began ([clock], ms). And a 409 for this share's
 * own key ([ShareOutcome.Busy.earlierTry]) is never repeated: the server answers it only after
 * waiting 30 s for the earlier upload (one a lost network cut off), which seconds more won't end.
 * It ends at once in the sheet's own Busy text, whose Retry sends it again with the same key.
 */
internal suspend fun uploadWithWaits(
    upload: suspend () -> ShareOutcome,
    stillBound: suspend () -> Boolean,
    first: Long = 0,
    wait: suspend (Long) -> Unit = { delay(it) },
    clock: () -> Long = { System.nanoTime() / 1_000_000 },
): ShareOutcome {
    if (first > 0) {
        wait(first)
        if (!stillBound()) return ShareOutcome.Busy(0)
    }
    val begun = clock()
    var waits = 0
    while (true) {
        val outcome = upload()
        if (outcome !is ShareOutcome.Busy || outcome.earlierTry) return outcome
        if (outcome.retryAfterMillis > ShareViewModel.AUTO_WAIT_MILLIS || waits++ >= ShareViewModel.AUTO_WAITS) return outcome
        if (clock() - begun + outcome.retryAfterMillis > AUTO_WAIT_TOTAL_MILLIS) return outcome
        wait(outcome.retryAfterMillis)
        if (!stillBound()) return ShareOutcome.Busy(0)
    }
}

/** No repeat of a busy upload starts later than this after the first began. */
internal const val AUTO_WAIT_TOTAL_MILLIS = 60_000L

/** What the upload's ongoing notification shows. */
internal sealed interface UploadBar {
    /** Reading the file and checking the sign-in: no bytes sent yet. */
    data object Preparing : UploadBar

    data class Sending(val percent: Int) : UploadBar

    /** Every byte is out; the server probes the video and queues the job. */
    data object Checking : UploadBar
}

internal fun uploadBar(progress: Float?): UploadBar = when {
    progress == null -> UploadBar.Preparing
    progress >= 1f -> UploadBar.Checking
    else -> UploadBar.Sending((progress * 100).toInt().coerceIn(0, 99))
}

/** The ongoing notification's id: untagged, as startForeground needs, and apart from the small ids the timers use. */
internal fun uploadProgressId(key: String): Int = 0x5000_0000 or (key.hashCode() and 0xFF_FFFF)
