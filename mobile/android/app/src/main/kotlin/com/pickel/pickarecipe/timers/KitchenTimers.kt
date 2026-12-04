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
 * with it. Main thread only: bridge handlers, the alarm receiver, [TimerService] and the activity
 * all run there.
 * The first use in a process finishes the timers that ended while it was gone and restores
 * every alarm.
 */
object KitchenTimers {
    private const val FILE = "kitchen-timers.json"
    private var store: TimerStore? = null
    private val main = Handler(Looper.getMainLooper())
    private var tick: Runnable? = null
    private const val RETRY_MS = 30_000L

    /** The alarm mode the alarms were last planned in; a different one on resume plans them again. */
    private var applied: AlarmMode? = null

    /** Whether they were planned for a Live Update; the user can turn promotion off in Settings. */
    private var appliedLive: Boolean? = null

    /**
     * Whether the notification grant was there when they were last planned: a countdown posted before it
     * stays hidden, so the grant (from the prompt a timer start opens, or Settings) posts them again.
     */
    private var appliedPost: Boolean? = null

    /** Timers rung while their end could not be saved; the later save does not ring them again. */
    private val rungUnsaved = HashSet<String>()

    fun store(context: Context): TimerStore = store ?: TimerStore(TimerFile(File(context.noBackupFilesDir, FILE))).also {
        store = it
        reconcile(context)
    }

    fun state(context: Context): TimerState = store(context).state

    /**
     * A bridge command on the list as it stands now: timers that already ended finish first.
     * False when the change could not be saved: nothing changed, and the caller says so.
     */
    fun command(context: Context, change: (TimerState, Long) -> TimerState): Boolean {
        val now = System.currentTimeMillis()
        return apply(context) { change(it.finishDue(now), now) }
    }

    fun finishDue(context: Context) {
        apply(context) { it.finishDue(System.currentTimeMillis()) }
    }

    /** A new process, a boot, an update or a new exact-alarm grant: finish what ended, then restore every alarm. */
    fun reconcile(context: Context) {
        val timers = store(context)
        val before = timers.state
        val mode = mode(context)
        when (val update = timers.update { it.finishDue(System.currentTimeMillis()) }) {
            is TimerUpdate.Changed -> follow(context, planUpdate(update, mode), update.after, mode)
            TimerUpdate.Unchanged -> follow(context, planTimers(before, before, mode), before, mode)
            is TimerUpdate.Failed -> {
                follow(context, planTimers(before, before, mode), before, mode, retry = true)
                unsaved(context, before, update)
            }
        }
    }

    /**
     * The app came back: if the exact-alarm grant changed while it was away (the user just
     * granted it in Settings), plan every alarm again. The grant's broadcast does the same;
     * this covers a missed or late broadcast. The Live Update guard alarm calls it too: in a
     * new process the store's first use already plans everything again. Also on every resume, which
     * follows the notification prompt: a new grant posts the countdowns and the service's notice again.
     */
    fun resumed(context: Context) {
        store(context)
        if (mode(context) != applied || liveChanged(context) || appliedPost != TimerNotices.canPost(context)) reconcile(context)
    }

    /** Whether the user turned promotion on or off since the countdowns were last planned. */
    fun liveChanged(context: Context): Boolean = liveChanged(TimerNotices.liveUpdates(context))

    /** [liveChanged] for a promotion setting the caller just read. */
    fun liveChanged(live: Boolean): Boolean = livePlanStale(appliedLive, live)

    fun mode(context: Context): AlarmMode {
        val exact = Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
            context.getSystemService(AlarmManager::class.java).canScheduleExactAlarms()
        return alarmMode(Build.VERSION.SDK_INT, exact)
    }

    private fun apply(context: Context, change: (TimerState) -> TimerState): Boolean {
        val timers = store(context)
        val before = timers.state
        return when (val update = timers.update(change)) {
            is TimerUpdate.Changed -> true.also {
                val mode = mode(context)
                follow(context, planUpdate(update, mode), update.after, mode)
            }
            TimerUpdate.Unchanged -> true
            is TimerUpdate.Failed -> false.also {
                unsaved(context, before, update)
                retick(context.applicationContext, before, retry = true)
            }
        }
    }

    /**
     * Not saved, so not applied: the list, the pages and the alarms stay as last saved. A timer
     * that ended rings anyway, once in this process, as a new process would ring it.
     */
    private fun unsaved(context: Context, before: TimerState, update: TimerUpdate.Failed) {
        val app = context.applicationContext
        for (action in planTimers(before, update.attempted, mode(app))) {
            if (action is TimerAction.Ring && rungUnsaved.add(action.timer.id)) TimerNotices.ring(app, action.timer)
        }
    }

    private fun follow(context: Context, actions: List<TimerAction>, after: TimerState, mode: AlarmMode, retry: Boolean = false) {
        val app = context.applicationContext
        val live = TimerNotices.liveUpdates(app)
        val liveId = soonest(after)?.id?.takeIf { live && timerServiceNeeded(after, mode) }
        for (action in withoutLiveCountdown(actions, liveId)) {
            when (action) {
                is TimerAction.Schedule -> TimerAlarms.schedule(app, action.timer, action.mode)
                is TimerAction.Unschedule -> TimerAlarms.cancel(app, action.id)
                is TimerAction.ShowCountdown -> TimerNotices.countdown(app, action.timer)
                is TimerAction.HideCountdown -> TimerNotices.hideCountdown(app, action.id)
                // Already rung while its end could not be saved.
                is TimerAction.Ring -> if (!rungUnsaved.remove(action.timer.id)) TimerNotices.ring(app, action.timer)
                is TimerAction.Silence -> TimerNotices.silence(app, action.id)
            }
        }
        retick(app, after, retry)
        applied = mode
        appliedLive = live
        appliedPost = TimerNotices.canPost(app)
        TimerService.sync(app, after, mode)
    }

    /**
     * While the process lives, the next end also finishes on the main looper: on time with the app
     * open, whatever the alarm mode, and with the app closed while [TimerService] holds its wake lock.
     */
    /** After a failed save the next try waits [RETRY_MS], so a full disk never spins the looper. */
    private fun retick(app: Context, state: TimerState, retry: Boolean = false) {
        tick?.let(main::removeCallbacks)
        val next = state.timers.filter { it.running }.minOfOrNull { it.endsAt } ?: return
        val run = Runnable { finishDue(app) }
        tick = run
        val delay = max(0L, next - System.currentTimeMillis())
        main.postDelayed(run, if (retry) max(delay, RETRY_MS) else delay)
    }
}
