package com.pickel.pickarecipe.share

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.text.BidiFormatter
import android.view.View
import androidx.annotation.StringRes
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.locale.AppLocales
import com.pickel.pickarecipe.timers.TimerTap

/** What to post when a video upload ends while no sheet for it is in sight. It carries the outcome itself. */
internal sealed interface UploadNotice {
    /** A tap opens job [jobId] on [server], as the sheet's Open does. */
    data class Started(val server: String, val jobId: String) : UploadNotice

    /** Anything else: the sheet's own [title] and [body]; a tap opens the app. */
    data class Ended(@StringRes val title: Int, @StringRes val body: Int) : UploadNotice

    /** A file that was not imported: the sheet's text for [problem], with the server's [limit] where it names one. */
    data class Failed(val problem: FileProblem, val limit: Long? = null) : UploadNotice
}

/**
 * The notice for an upload to [server] that ended in [outcome], with the strings the sheet shows
 * for it. A closed sheet can't offer Retry: after Unreachable or Busy the user shares again.
 */
internal fun noticeOf(outcome: ShareOutcome, server: String): UploadNotice? = when (outcome) {
    is ShareOutcome.Started -> UploadNotice.Started(server, outcome.jobId)
    is ShareOutcome.Failed -> UploadNotice.Failed(outcome.problem, outcome.limit)
    // A video is a file: its texts never ask to share a link again.
    ShareOutcome.SignedOut -> UploadNotice.Ended(R.string.share_signed_out_title, R.string.share_signed_out_file_body)
    ShareOutcome.Unreachable -> UploadNotice.Ended(R.string.share_unreachable_title, R.string.share_unreachable_body)
    is ShareOutcome.Busy -> if (outcome.earlierTry) {
        UploadNotice.Ended(R.string.share_busy_earlier_title, R.string.share_busy_earlier_body)
    } else {
        UploadNotice.Ended(R.string.share_busy_title, R.string.share_busy_body)
    }
    ShareOutcome.Refused -> UploadNotice.Ended(R.string.share_refused_file_title, R.string.share_refused_file_body)
    is ShareOutcome.Staged -> null
}

/** One notification per share, by its idempotency [key], so two shares at once each keep theirs. */
internal fun uploadNoticeTag(key: String) = "share-upload-$key"

/**
 * Posted on the "Recipe jobs" channel with the id P2-9's job notices use, so a sign-out's
 * [com.pickel.pickarecipe.push.JobNotices.cancelAll] clears them too; the tag tells shares apart.
 * Nothing in it depends on finding this sheet's task again: a failure's tap opens the app.
 * Its text is in the app's own language ([AppLocales.localized]), not the service context's.
 */
internal object UploadNotices {
    /** Also the upload's ongoing notification's channel: [VideoUploadService] posts it silently. */
    const val CHANNEL = "jobs"
    private const val ID = 1

    /** Whether a notice would be seen: notifications on, the permission on API 33+, and the channel not silenced. */
    fun canShow(context: Context): Boolean {
        val manager = NotificationManagerCompat.from(context)
        if (!manager.areNotificationsEnabled() || !permitted(context)) return false
        ensureChannel(context)
        return manager.getNotificationChannel(CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
    }

    fun show(context: Context, key: String, notice: UploadNotice) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        val text = AppLocales.localized(context)
        ensureChannel(context, text)
        val tag = uploadNoticeTag(key)
        val (title, body, tap) = when (notice) {
            is UploadNotice.Started -> Triple(
                text.getString(R.string.share_upload_notice_started_title),
                text.getString(R.string.share_started_body),
                TimerTap.pending(context, notice.server.trimEnd('/'), "/jobs/${Uri.encode(notice.jobId)}", tag),
            )
            is UploadNotice.Ended -> Triple(text.getString(notice.title), text.getString(notice.body), launch(context))
            is UploadNotice.Failed -> Triple(
                text.getString(problemText(notice.problem).first),
                problemBody(text, notice.problem, notice.limit, BidiFormatter.getInstance(isRtl(text))),
                launch(context),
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

    private fun launch(context: Context) = context.packageManager.getLaunchIntentForPackage(context.packageName)?.let {
        PendingIntent.getActivity(context, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }

    /** The sheet is in sight again: it says the rest itself. */
    fun cancel(context: Context, key: String) = NotificationManagerCompat.from(context).cancel(uploadNoticeTag(key), ID)

    private fun permitted(context: Context) = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun isRtl(context: Context) = context.resources.configuration.layoutDirection == View.LAYOUT_DIRECTION_RTL

    /** [text] is [context] in the app's language; a caller that has it already passes it, saving a read below API 33. */
    fun ensureChannel(context: Context, text: Context = AppLocales.localized(context)) {
        val channel = NotificationChannel(CHANNEL, text.getString(R.string.push_channel_jobs), NotificationManager.IMPORTANCE_DEFAULT).apply {
            description = text.getString(R.string.push_channel_jobs_description)
        }
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }
}
