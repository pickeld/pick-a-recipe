package com.pickel.pickarecipe.push

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.timers.TimerTap
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** A decrypted push from ui/push.py: `{title, body, url, tag}`. */
data class JobNotice(val title: String, val body: String, val path: String, val tag: String) {
    companion object {
        private const val DEFAULT_TAG = "pick-a-recipe"
        private const val MAX_TAG = 128
        private const val MAX_TITLE = 120
        private const val MAX_BODY = 300
        private val json = Json { ignoreUnknownKeys = true }

        /**
         * Null for anything that is not that JSON object. A link that is not a content path
         * the server could land a handoff on opens the start page instead, as the server's own
         * check would; the server already bounds the text, and this bounds it again.
         */
        fun parse(plaintext: ByteArray): JobNotice? {
            val body = runCatching { json.parseToJsonElement(plaintext.decodeToString()) as? JsonObject }.getOrNull() ?: return null
            fun text(key: String) = (body[key] as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.content
            return JobNotice(
                title = text("title").orEmpty().take(MAX_TITLE),
                body = text("body").orEmpty().take(MAX_BODY),
                path = TimerTap.contentPath(text("url")) ?: "/",
                tag = text("tag")?.takeIf { it.isNotEmpty() && it.length <= MAX_TAG } ?: DEFAULT_TAG,
            )
        }
    }
}

/**
 * P2-9: recipe job outcomes on the "Recipe jobs" channel. A notice replaces the earlier one with
 * the same tag, as the web's service worker does, so one job leaves one notification.
 */
object JobNotices {
    private const val CHANNEL = "jobs"
    private const val ID = 1

    fun show(context: Context, server: String, notice: JobNotice) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        channel(context)
        val notification = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification_job)
            .setContentTitle(notice.title.ifEmpty { context.getString(R.string.app_name) })
            .setContentText(notice.body.takeIf { it.isNotEmpty() })
            .setStyle(NotificationCompat.BigTextStyle().bigText(notice.body))
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setPriority(NotificationCompat.PRIORITY_DEFAULT)
            .setAutoCancel(true)
            .setContentIntent(TimerTap.pending(context, server, notice.path, notice.tag))
            .build()
        NotificationManagerCompat.from(context).notify(notice.tag, ID, notification)
    }

    /** Clears every job notice still showing: they belong to a session that has ended. */
    fun cancelAll(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        manager.activeNotifications.filter { it.id == ID && it.notification.channelId == CHANNEL }.forEach { manager.cancel(it.tag, it.id) }
    }

    private fun channel(context: Context) {
        val channel = NotificationChannel(CHANNEL, context.getString(R.string.push_channel_jobs), NotificationManager.IMPORTANCE_DEFAULT).apply {
            description = context.getString(R.string.push_channel_jobs_description)
        }
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }
}
