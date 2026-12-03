package com.pickel.pickarecipe.timers

import android.app.AlarmManager
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import java.io.File
import kotlin.math.max

/**
 * P2-7: the process's one [TimerStore], and what keeps the alarms and notifications in line
 * with it. Main thread only: bridge handlers, the alarm receiver and the activity all run there.
 * The first use in a process finishes the timers that ended while it was gone and restores
 * every alarm.
 */
object KitchenTimers {
    private const val FILE = "kitchen-timers.json"
    private var store: TimerStore? = null
    private val main = Handler(Looper.getMainLooper())
    private var tick: Runnable? = null

    fun store(context: Context): TimerStore = store ?: TimerStore(TimerFile(File(context.noBackupFilesDir, FILE))).also {
        store = it
        reconcile(context)
    }

    fun state(context: Context): TimerState = store(context).state

    /** A bridge command on the list as it stands now: timers that already ended finish first. */
    fun command(context: Context, change: (TimerState, Long) -> TimerState) {
        val now = System.currentTimeMillis()
        apply(context) { change(it.finishDue(now), now) }
    }

    fun finishDue(context: Context) = apply(context) { it.finishDue(System.currentTimeMillis()) }

    /** A new process, a boot, an update or a new exact-alarm grant: finish what ended, then restore every alarm. */
    fun reconcile(context: Context) {
        val timers = store(context)
        val before = timers.state
        val after = timers.update { it.finishDue(System.currentTimeMillis()) }?.second ?: before
        follow(context, before, after)
    }

    fun mode(context: Context): AlarmMode {
        val exact = Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
            context.getSystemService(AlarmManager::class.java).canScheduleExactAlarms()
        return alarmMode(Build.VERSION.SDK_INT, exact)
    }

    private fun apply(context: Context, change: (TimerState) -> TimerState) {
        val (before, after) = store(context).update(change) ?: return
        follow(context, before, after)
    }

    private fun follow(context: Context, before: TimerState, after: TimerState) {
        val app = context.applicationContext
        for (action in planTimers(before, after, mode(app))) {
            when (action) {
                is TimerAction.Schedule -> TimerAlarms.schedule(app, action.timer, action.mode)
                is TimerAction.Unschedule -> TimerAlarms.cancel(app, action.id)
                is TimerAction.ShowCountdown -> TimerNotices.countdown(app, action.timer)
                is TimerAction.HideCountdown -> TimerNotices.hideCountdown(app, action.id)
                is TimerAction.Ring -> TimerNotices.ring(app, action.timer)
                is TimerAction.Silence -> TimerNotices.silence(app, action.id)
            }
        }
        retick(app, after)
    }

    /** While the process lives, the next end also finishes on the main looper: on time with the app open, whatever the alarm mode. */
    private fun retick(app: Context, state: TimerState) {
        tick?.let(main::removeCallbacks)
        val next = state.timers.filter { it.running }.minOfOrNull { it.endsAt } ?: return
        val run = Runnable { finishDue(app) }
        tick = run
        main.postDelayed(run, max(0L, next - System.currentTimeMillis()))
    }
}
