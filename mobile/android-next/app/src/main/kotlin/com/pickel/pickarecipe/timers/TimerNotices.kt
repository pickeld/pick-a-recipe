package com.pickel.pickarecipe.timers

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.RingtoneManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.pickel.pickarecipe.R

/**
 * P2-7: a timer's notifications, tagged with its id. The ring sounds as an alarm and repeats
 * until it is tapped or dismissed. The countdown shows only without an exact alarm, grouped
 * under [TimerService]'s notification while the service runs.
 */
object TimerNotices {
    private const val RING_CHANNEL = "timers_ring"
    private const val COUNTDOWN_CHANNEL = "timers_countdown"
    private const val RING_ID = 1
    private const val COUNTDOWN_ID = 2
    private const val COUNTDOWN_GROUP = "com.pickel.pickarecipe.timers.COUNTDOWN"

    /** [TimerService]'s foreground notification; untagged, so it never meets a timer's. */
    const val SERVICE_ID = 3

    fun ring(context: Context, timer: KitchenTimer) {
        val notification = NotificationCompat.Builder(context, RING_CHANNEL)
            .setSmallIcon(R.drawable.ic_timer)
            .setContentTitle(context.getString(R.string.timers_done_title, timer.label))
            .setContentText(timer.recipe.ifEmpty { context.getString(R.string.timers_done_text) })
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setAutoCancel(true)
            .setContentIntent(TimerTap.pending(context, timer))
            .build()
        notification.flags = notification.flags or Notification.FLAG_INSISTENT
        post(context, timer.id, RING_ID, notification)
    }

    fun countdown(context: Context, timer: KitchenTimer) {
        val notification = NotificationCompat.Builder(context, COUNTDOWN_CHANNEL)
            .setSmallIcon(R.drawable.ic_timer)
            .setContentTitle(timer.label)
            .setContentText(timer.recipe.takeIf { it.isNotEmpty() })
            .setOngoing(true)
            .setSilent(true)
            .setOnlyAlertOnce(true)
            .setShowWhen(true)
            .setWhen(timer.endsAt)
            .setUsesChronometer(true)
            .setChronometerCountDown(true)
            .setGroup(COUNTDOWN_GROUP)
            .setContentIntent(TimerTap.pending(context, timer))
            .build()
        post(context, timer.id, COUNTDOWN_ID, notification)
    }

    /**
     * The foreground service's notification: the summary of the countdowns, counting down to
     * the timer that ends first ([next]). Shown by `startForeground`, which needs no
     * POST_NOTIFICATIONS; without that grant it only appears in the task manager.
     */
    fun service(context: Context, next: KitchenTimer?): Notification {
        channels(context)
        return NotificationCompat.Builder(context, COUNTDOWN_CHANNEL)
            .setSmallIcon(R.drawable.ic_timer)
            .setContentTitle(context.getString(R.string.timers_service_title))
            .setContentText(next?.label)
            .setOngoing(true)
            .setSilent(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_STOPWATCH)
            .setGroup(COUNTDOWN_GROUP)
            .setGroupSummary(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .apply {
                if (next != null) {
                    setShowWhen(true).setWhen(next.endsAt).setUsesChronometer(true).setChronometerCountDown(true)
                    setContentIntent(TimerTap.pending(context, next))
                }
            }
            .build()
    }

    fun hideCountdown(context: Context, id: String) = NotificationManagerCompat.from(context).cancel(id, COUNTDOWN_ID)

    fun silence(context: Context, id: String) = NotificationManagerCompat.from(context).cancel(id, RING_ID)

    private fun post(context: Context, tag: String, id: Int, notification: Notification) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            return
        }
        channels(context)
        NotificationManagerCompat.from(context).notify(tag, id, notification)
    }

    private fun channels(context: Context) {
        val manager = context.getSystemService(NotificationManager::class.java)
        val ring = NotificationChannel(RING_CHANNEL, context.getString(R.string.timers_channel_ring), NotificationManager.IMPORTANCE_HIGH).apply {
            description = context.getString(R.string.timers_channel_ring_description)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            enableVibration(true)
            setSound(
                RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM),
                AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build(),
            )
        }
        val countdown = NotificationChannel(COUNTDOWN_CHANNEL, context.getString(R.string.timers_channel_countdown), NotificationManager.IMPORTANCE_LOW).apply {
            description = context.getString(R.string.timers_channel_countdown_description)
            setShowBadge(false)
        }
        manager.createNotificationChannels(listOf(ring, countdown))
    }
}
