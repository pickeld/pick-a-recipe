package com.pickel.pickarecipe.timers

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.SystemClock
import android.net.Uri
import androidx.core.net.toUri

/** P2-7: one alarm per running timer, delivered to [TimerAlarmReceiver]. */
object TimerAlarms {
    const val ACTION_RING = "com.pickel.pickarecipe.timers.RING"
    const val ACTION_LIVE_GUARD = "com.pickel.pickarecipe.timers.LIVE_GUARD"

    /** What `setWindow` asks for; from API 31 the system may stretch it to 10 minutes. TimerService rings on time meanwhile. */
    private const val WINDOW_MS = 60_000L

    fun schedule(context: Context, timer: KitchenTimer, mode: AlarmMode) {
        val alarms = context.getSystemService(AlarmManager::class.java)
        val intent = pending(context, timer.id)
        val exact = Build.VERSION.SDK_INT < Build.VERSION_CODES.S || alarms.canScheduleExactAlarms()
        try {
            if (mode == AlarmMode.EXACT && exact) {
                alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, timer.endsAt, intent)
            } else {
                alarms.setWindow(AlarmManager.RTC_WAKEUP, timer.endsAt, WINDOW_MS, intent)
            }
        } catch (e: SecurityException) {
            // The grant went away between the check and the call.
            alarms.setWindow(AlarmManager.RTC_WAKEUP, timer.endsAt, WINDOW_MS, intent)
        }
    }

    fun cancel(context: Context, id: String) {
        context.getSystemService(AlarmManager::class.java).cancel(pending(context, id))
    }

    /**
     * A dead man's switch for the Live Update: each repost moves it [LIVE_GUARD_MS] ahead, so it
     * fires only once the reposts stop. Not a wakeup alarm: the shade is seen only when the
     * device is awake anyway.
     */
    fun guardLive(context: Context) {
        context.getSystemService(AlarmManager::class.java)
            .set(AlarmManager.ELAPSED_REALTIME, SystemClock.elapsedRealtime() + LIVE_GUARD_MS, guardPending(context))
    }

    fun cancelLiveGuard(context: Context) {
        context.getSystemService(AlarmManager::class.java).cancel(guardPending(context))
    }

    private fun guardPending(context: Context): PendingIntent = PendingIntent.getBroadcast(
        context,
        0,
        Intent(context, TimerAlarmReceiver::class.java).setAction(ACTION_LIVE_GUARD),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    // The data URI makes each timer's intent distinct, so one timer's alarm never replaces another's.
    private fun pending(context: Context, id: String): PendingIntent = PendingIntent.getBroadcast(
        context,
        0,
        Intent(context, TimerAlarmReceiver::class.java).setAction(ACTION_RING).setData("par-timer:${Uri.encode(id)}".toUri()),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
}
