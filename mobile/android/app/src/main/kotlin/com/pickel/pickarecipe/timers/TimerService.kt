package com.pickel.pickarecipe.timers

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat

/**
 * Rings timers on time without `SCHEDULE_EXACT_ALARM` (never `USE_EXACT_ALARM`). While a timer
 * runs in [AlarmMode.WINDOW], this foreground service shows the countdown and holds a partial
 * wake lock until the next end, so [KitchenTimers]' main-looper tick finishes it on time with
 * the screen locked; a foreground service's wake lock also holds in Doze. Type `specialUse`:
 * see the manifest's `PROPERTY_SPECIAL_USE_FGS_SUBTYPE`.
 *
 * It stops when no timer runs, or when the grant arrives and exact alarms take over. If it
 * cannot start (the app is in the background, `ForegroundServiceStartNotAllowedException` from
 * API 31), the `setWindow` alarm and the countdown notifications that [planTimers] keeps for
 * [AlarmMode.WINDOW] stay as the fallback.
 */
class TimerService : Service() {
    private var wakeLock: PowerManager.WakeLock? = null
    private val handler = Handler(Looper.getMainLooper())

    /**
     * A Live Update's bar moves only when posted again; not once the user has swiped it away.
     * If the user turned promotion off or back on meanwhile, the countdowns are planned again
     * first: the soonest timer's own countdown is hidden while it is the Live Update, and comes
     * back without it. While promotion stays off this only looks again ([liveNextCheck]).
     */
    private val liveTick = Runnable {
        val live = TimerNotices.liveUpdates(this)
        when {
            KitchenTimers.liveChanged(live) -> KitchenTimers.reconcile(this)
            !live -> probeAgain()
            TimerNotices.serviceShown(this) -> refresh(KitchenTimers.state(this), KitchenTimers.mode(this))
        }
    }

    private fun probeAgain() {
        handler.postDelayed(liveTick, LIVE_PROBE_MS)
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        running = this
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // The first use of the store in a new process reconciles, which may already sync here.
        val state = KitchenTimers.state(this)
        refresh(state, KitchenTimers.mode(this))
        return if (running === this) START_STICKY else START_NOT_STICKY
    }

    /** Foreground first, always: a service started with `startForegroundService` must call it, even to stop. */
    fun refresh(state: TimerState, mode: AlarmMode) {
        val needed = timerServiceNeeded(state, mode)
        if (!enterForeground(state)) {
            // A Live Update stood in for this timer's countdown (withoutLiveCountdown).
            if (needed) soonest(state)?.let { TimerNotices.countdown(this, it) }
            return finish()
        }
        if (!needed) return finish()
        val now = System.currentTimeMillis()
        hold(wakeLockMillis(state, now))
        handler.removeCallbacks(liveTick)
        val next = soonest(state) ?: return
        val live = TimerNotices.liveUpdates(this)
        if (live) {
            // The system removes this notification if the process dies, and the soonest timer has
            // no countdown of its own: the guard brings it back in a new process.
            TimerAlarms.guardLive(this)
        } else {
            TimerAlarms.cancelLiveGuard(this)
        }
        liveNextCheck(TimerNotices.liveUpdateSupported(), live, next.endsAt - now)?.let { handler.postDelayed(liveTick, it) }
    }

    private fun enterForeground(state: TimerState): Boolean = try {
        val notification = TimerNotices.service(this, state)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceCompat.startForeground(this, TimerNotices.SERVICE_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            // API 29-33 know no specialUse; the manifest's type applies.
            startForeground(TimerNotices.SERVICE_ID, notification)
        }
        true
    } catch (e: IllegalStateException) {
        // ForegroundServiceStartNotAllowedException (API 31+) is one: a sticky restart from the background.
        false
    } catch (e: SecurityException) {
        // A missing FOREGROUND_SERVICE or FOREGROUND_SERVICE_SPECIAL_USE.
        false
    }

    private fun hold(millis: Long) {
        val lock = wakeLock ?: getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, WAKE_TAG)
            .apply { setReferenceCounted(false) }
            .also { wakeLock = it }
        lock.acquire(millis)
    }

    private fun finish() {
        if (running === this) running = null
        handler.removeCallbacks(liveTick)
        TimerAlarms.cancelLiveGuard(this)
        release()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun release() {
        wakeLock?.takeIf { it.isHeld }?.release()
    }

    override fun onDestroy() {
        if (running === this) running = null
        handler.removeCallbacks(liveTick)
        TimerAlarms.cancelLiveGuard(this)
        release()
        super.onDestroy()
    }

    companion object {
        private const val WAKE_TAG = "PickARecipe:kitchenTimers"

        /** The live service in this process, or null. Main thread only. */
        private var running: TimerService? = null

        /** Brings the service in line with the timers: start, refresh or stop. */
        fun sync(context: Context, state: TimerState, mode: AlarmMode) {
            val service = running
            val needed = timerServiceNeeded(state, mode)
            when {
                service != null -> service.refresh(state, mode)
                needed -> try {
                    ContextCompat.startForegroundService(context, Intent(context, TimerService::class.java))
                } catch (e: IllegalStateException) {
                    // Started from the background (ForegroundServiceStartNotAllowedException from
                    // API 31): the window alarm and the countdown notifications stay, the soonest's too.
                    soonest(state)?.let { TimerNotices.countdown(context, it) }
                }
            }
        }
    }
}
