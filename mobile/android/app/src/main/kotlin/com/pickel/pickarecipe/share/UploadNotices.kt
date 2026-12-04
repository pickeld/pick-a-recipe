package com.pickel.pickarecipe.share

import android.Manifest
import android.app.Activity
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.timers.TimerTap

/** What to post when a video upload ends while its sheet is out of sight. */
internal sealed interface UploadNotice {
    /** A tap opens job [jobId] on [server], as the sheet's Open does. */
    data class Started(val server: String, val jobId: String) : UploadNotice

    /** Anything else: a tap brings the sheet back to say what happened. */
    data object Ended : UploadNotice
}

/** Null unless the upload in [before] ([holdsOpen]) ended in [now] while the sheet was not [visible]. */
internal fun uploadNotice(before: ShareState, now: ShareState, visible: Boolean): UploadNotice? {
    if (visible || !holdsOpen(before) || holdsOpen(now)) return null
    val started = now as? ShareState.Started
    return if (started?.server != null && started.jobId != null) UploadNotice.Started(started.server, started.jobId) else UploadNotice.Ended
}

/**
 * One notification per share task, on the "Recipe jobs" channel P2-9's job notices use, so a
 * sign-out's [com.pickel.pickarecipe.push.JobNotices.cancelAll] clears it too. Skipped without
 * the notification permission.
 */
internal object UploadNotices {
    private const val CHANNEL = "jobs"
    private const val ID = 1

    private fun tag(activity: Activity) = "share-upload-${activity.taskId}"

    fun show(activity: Activity, notice: UploadNotice) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(activity, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        channel(activity)
        val tag = tag(activity)
        val (title, tap) = when (notice) {
            is UploadNotice.Started -> R.string.share_upload_notice_started_title to
                TimerTap.pending(activity, notice.server.trimEnd('/'), "/jobs/${Uri.encode(notice.jobId)}", tag)
            // The share's own intent, without its grants: it brings this task back rather than starting a new sheet.
            UploadNotice.Ended -> R.string.share_upload_notice_failed_title to PendingIntent.getActivity(
                activity,
                activity.taskId,
                Intent(activity.intent).setFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
        }
        val body = if (notice is UploadNotice.Started) R.string.share_started_body else R.string.share_upload_notice_failed_body
        val notification = NotificationCompat.Builder(activity, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification_job)
            .setContentTitle(activity.getString(title))
            .setContentText(activity.getString(body))
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setAutoCancel(true)
            .setContentIntent(tap)
            .build()
        NotificationManagerCompat.from(activity).notify(tag, ID, notification)
    }

    /** The sheet is in sight again: it says the rest itself. */
    fun cancel(activity: Activity) = NotificationManagerCompat.from(activity).cancel(tag(activity), ID)

    private fun channel(context: Context) {
        val channel = NotificationChannel(CHANNEL, context.getString(R.string.push_channel_jobs), NotificationManager.IMPORTANCE_DEFAULT).apply {
            description = context.getString(R.string.push_channel_jobs_description)
        }
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }
}
