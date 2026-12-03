package com.pickel.pickarecipe.timers

import android.app.AlarmManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * P2-7: a timer's alarm finishes every timer that has ended, which rings them. A boot, an app
 * update or a new exact-alarm grant restores the alarms, since the system dropped or changed them.
 */
class TimerAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            TimerAlarms.ACTION_RING -> KitchenTimers.finishDue(context)
            Intent.ACTION_BOOT_COMPLETED,
            Intent.ACTION_MY_PACKAGE_REPLACED,
            AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED,
            -> KitchenTimers.reconcile(context)
        }
    }
}
