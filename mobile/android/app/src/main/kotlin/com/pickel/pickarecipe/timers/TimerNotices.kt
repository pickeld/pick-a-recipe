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
import androidx.core.graphics.drawable.IconCompat
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.locale.AppLocales

/**
 * P2-7: a timer's notifications, tagged with its id. The ring sounds as an alarm and repeats
 * until it is tapped or dismissed; where allowed, it also wakes the screen with [TimerRingActivity]. The countdown shows only without an exact alarm, grouped
 * under [TimerService]'s notification while the service runs, which on API 36.1+ may instead be
 * a Live Update for the timer that ends first (TimerLive.kt). Their own words are in the app's
 * language ([AppLocales.localized]), not the application or service context's; a timer's label
 * and recipe are the page's.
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
        val words = AppLocales.localized(context)
        val notification = NotificationCompat.Builder(context, RING_CHANNEL)
            .setSmallIcon(R.drawable.ic_timer)
            .setContentTitle(words.getString(R.string.timers_done_title, timer.label))
            .setContentText(timer.recipe.ifEmpty { words.getString(R.string.timers_done_text) })
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setAutoCancel(true)
            .setContentIntent(TimerTap.pending(context, timer))
            .apply { if (canFullScreen(context)) setFullScreenIntent(TimerRingActivity.pending(context, timer), true) }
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
     * The foreground service's notification: the summary of the countdowns ([serviceSummary]),
     * counting down to the timer that ends first. Shown by `startForeground`, which needs no
     * POST_NOTIFICATIONS; without that grant it only appears in the task manager.
     */
    fun service(context: Context, state: TimerState, live: Boolean = liveUpdates(context), now: Long = System.currentTimeMillis()): Notification {
        channels(context)
        val words = AppLocales.localized(context)
        val summary = serviceSummary(state)
        val next = when (summary) {
            ServiceSummary.Idle -> null
            is ServiceSummary.One -> summary.timer
            is ServiceSummary.Many -> summary.next
        }
        val (title, text) = when (summary) {
            ServiceSummary.Idle -> words.getString(R.string.timers_service_title) to null
            is ServiceSummary.One -> summary.timer.label to summary.timer.recipe.takeIf { it.isNotEmpty() }
            is ServiceSummary.Many -> words.resources.getQuantityString(R.plurals.timers_service_running, summary.count, summary.count) to
                words.getString(R.string.timers_service_next, summary.next.label)
        }
        val builder = NotificationCompat.Builder(context, COUNTDOWN_CHANNEL)
            .setSmallIcon(R.drawable.ic_timer)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(true)
            .setSilent(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_STOPWATCH)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .apply {
                if (next != null) {
                    setShowWhen(true).setWhen(next.endsAt).setUsesChronometer(true).setChronometerCountDown(true)
                    setContentIntent(TimerTap.pending(context, next))
                }
            }
        if (live && next != null) promote(context, builder, next, now) else builder.setGroup(COUNTDOWN_GROUP).setGroupSummary(true)
        return builder.build()
    }

    /**
     * A Live Update ([liveUpdateSdk]): ongoing, titled, not colorized, no custom view, not a group
     * summary, on a channel above IMPORTANCE_MIN, as promotion requires. The system decides; if it
     * declines, this is an ordinary ongoing notification with a progress bar.
     */
    private fun promote(context: Context, builder: NotificationCompat.Builder, timer: KitchenTimer, now: Long) {
        val progress = liveProgress(timer, now)
        val words = AppLocales.localized(context)
        val chip = when (val it = liveChip(timer.endsAt - now)) {
            null -> null
            is LiveChip.Minutes -> words.getString(R.string.timers_live_minutes, it.count)
            is LiveChip.Hours -> words.getString(R.string.timers_live_hours, it.count)
        }
        builder.setRequestPromotedOngoing(true)
            .setShortCriticalText(chip)
            .setStyle(
                NotificationCompat.ProgressStyle()
                    .setProgressSegments(listOf(NotificationCompat.ProgressStyle.Segment(progress.total)))
                    .setProgress(progress.elapsed)
                    .setProgressTrackerIcon(IconCompat.createWithResource(context, R.drawable.ic_timer)),
            )
    }

    /** API 36.1+ and the user's promotion setting on: [service] is a Live Update. */
    fun liveUpdates(context: Context): Boolean = liveUpdateSupported() &&
        NotificationManagerCompat.from(context).canPostPromotedNotifications()

    fun liveUpdateSupported(): Boolean = Build.VERSION.SDK_INT >= Build.VERSION_CODES.BAKLAVA &&
        liveUpdateSdk(Build.VERSION.SDK_INT, Build.VERSION.SDK_INT_FULL)

    /** Whether [service]'s notification is still up: the user may have swiped it away. */
    fun serviceShown(context: Context): Boolean = context.getSystemService(NotificationManager::class.java)
        .activeNotifications.any { it.id == SERVICE_ID && it.tag == null }

    /**
     * Whether the ring may open [TimerRingActivity] over the lock screen. From API 34 Play grants
     * USE_FULL_SCREEN_INTENT only to alarm and calling apps, and the user can turn it off; without
     * it the ring stays a heads-up alarm notification, which is what it was before.
     */
    fun canFullScreen(context: Context): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.UPSIDE_DOWN_CAKE ||
            context.getSystemService(NotificationManager::class.java).canUseFullScreenIntent()

    fun hideCountdown(context: Context, id: String) = NotificationManagerCompat.from(context).cancel(id, COUNTDOWN_ID)

    fun silence(context: Context, id: String) = NotificationManagerCompat.from(context).cancel(id, RING_ID)

    /** The ids of the timers whose ring notification is still up. */
    fun ringing(context: Context): Set<String> = context.getSystemService(NotificationManager::class.java)
        .activeNotifications.filter { it.id == RING_ID && it.tag != null }.mapTo(mutableSetOf()) { it.tag }

    /** Android 13+ needs POST_NOTIFICATIONS for any notification to show, the foreground service's included. */
    fun canPost(context: Context): Boolean = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED

    private fun post(context: Context, tag: String, id: Int, notification: Notification) {
        // Checked inline, as lint's MissingPermission wants it.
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
        val words = AppLocales.localized(context)
        val ring = NotificationChannel(RING_CHANNEL, words.getString(R.string.timers_channel_ring), NotificationManager.IMPORTANCE_HIGH).apply {
            description = words.getString(R.string.timers_channel_ring_description)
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
        val countdown = NotificationChannel(COUNTDOWN_CHANNEL, words.getString(R.string.timers_channel_countdown), NotificationManager.IMPORTANCE_LOW).apply {
            description = words.getString(R.string.timers_channel_countdown_description)
            setShowBadge(false)
        }
        manager.createNotificationChannels(listOf(ring, countdown))
    }
}
