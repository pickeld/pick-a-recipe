package com.pickel.pickarecipe.share

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.annotation.StringRes
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.timers.TimerTap

/** What to post when a video upload ends while its sheet is out of sight. It carries the outcome itself. */
internal sealed interface UploadNotice {
    /** A tap opens job [jobId] on [server], as the sheet's Open does. */
    data class Started(val server: String, val jobId: String) : UploadNotice

    /** Anything else: the sheet's own [title] and [body]; a tap opens the app. */
    data class Ended(@StringRes val title: Int, @StringRes val body: Int) : UploadNotice
}

/** What happens when a video upload ends out of sight. */
internal sealed interface UploadEnd {
    /**
     * Post [notice]. The task leaves Recents again, unless [keepListed]: an outcome the sheet can
     * retry keeps it listed until the sheet is seen, since the notice's tap opens only the app.
     */
    data class Notify(val notice: UploadNotice, val keepListed: Boolean = false) : UploadEnd

    /** No notice can say it (none may be shown, or the sheet must ask again): Recents keeps the task until the sheet is seen. */
    data object KeepListed : UploadEnd
}

/** Null unless the upload in [before] ([holdsOpen]) ended in [now] while the sheet was not [visible]. */
internal fun uploadEnd(before: ShareState, now: ShareState, visible: Boolean, canNotify: Boolean): UploadEnd? {
    if (visible || !holdsOpen(before) || holdsOpen(now)) return null
    val notice = uploadNotice(now)
    if (notice == null || !canNotify) return UploadEnd.KeepListed
    return UploadEnd.Notify(notice, keepListed = now is ShareState.Unreachable || now is ShareState.Busy)
}

/** The notice for [now], with the strings the sheet shows for it; null when only the sheet can go on (it asks again). */
internal fun uploadNotice(now: ShareState): UploadNotice? = when (now) {
    is ShareState.Started -> if (now.server != null && now.jobId != null) {
        UploadNotice.Started(now.server, now.jobId)
    } else {
        UploadNotice.Ended(R.string.share_started_title, R.string.share_started_body)
    }
    is ShareState.Failed -> problemText(now.problem).let { (title, body) -> UploadNotice.Ended(title, body) }
    ShareState.SignedOut -> UploadNotice.Ended(R.string.share_signed_out_title, R.string.share_signed_out_body)
    is ShareState.Unreachable -> UploadNotice.Ended(R.string.share_unreachable_title, R.string.share_unreachable_body)
    is ShareState.Busy -> UploadNotice.Ended(R.string.share_busy_title, R.string.share_busy_body)
    ShareState.Refused -> UploadNotice.Ended(R.string.share_refused_title, R.string.share_refused_body)
    ShareState.StorageFailed -> UploadNotice.Ended(R.string.auth_storage_title, R.string.auth_storage_body)
    is ShareState.Confirm, is ShareState.Working, is ShareState.Staged, ShareState.NoLink -> null
}

/** One notification per share, by its idempotency [key], so two shares at once each keep theirs. */
internal fun uploadNoticeTag(key: String) = "share-upload-$key"

/**
 * Posted on the "Recipe jobs" channel with the id P2-9's job notices use, so a sign-out's
 * [com.pickel.pickarecipe.push.JobNotices.cancelAll] clears them too; the tag tells shares apart.
 * Nothing in it depends on finding this sheet's task again: a failure's tap opens the app.
 */
internal object UploadNotices {
    private const val CHANNEL = "jobs"
    private const val ID = 1

    /** Whether a notice would be seen: notifications on, the permission on API 33+, and the channel not silenced. */
    fun canShow(context: Context): Boolean {
        val manager = NotificationManagerCompat.from(context)
        if (!manager.areNotificationsEnabled() || !permitted(context)) return false
        channel(context)
        return manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
    }

    fun show(context: Context, key: String, notice: UploadNotice) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        channel(context)
        val tag = uploadNoticeTag(key)
        val (title, body, tap) = when (notice) {
            is UploadNotice.Started -> Triple(
                context.getString(R.string.share_upload_notice_started_title),
                context.getString(R.string.share_started_body),
                TimerTap.pending(context, notice.server.trimEnd('/'), "/jobs/${Uri.encode(notice.jobId)}", tag),
            )
            is UploadNotice.Ended -> Triple(
                context.getString(notice.title),
                context.getString(notice.body),
                context.packageManager.getLaunchIntentForPackage(context.packageName)?.let {
                    PendingIntent.getActivity(context, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                },
            )
        }
        val notification = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification_job)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setAutoCancel(true)
            .setContentIntent(tap)
            .build()
        NotificationManagerCompat.from(context).notify(tag, ID, notification)
    }

    /** The sheet is in sight again: it says the rest itself. */
    fun cancel(context: Context, key: String) = NotificationManagerCompat.from(context).cancel(uploadNoticeTag(key), ID)

    private fun permitted(context: Context) = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun channel(context: Context) {
        val channel = NotificationChannel(CHANNEL, context.getString(R.string.push_channel_jobs), NotificationManager.IMPORTANCE_DEFAULT).apply {
            description = context.getString(R.string.push_channel_jobs_description)
        }
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }
}
