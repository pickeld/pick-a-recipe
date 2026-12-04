package com.pickel.pickarecipe.timers

import android.annotation.SuppressLint
import android.app.Activity
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.launch.LaunchActivity

/**
 * Feature wave 1: the kitchen timer as a Quick Settings tile ([tileModel]). A tap pauses, resumes
 * or stops the timer shown through [KitchenTimers.command], the bridge's and the widget's path,
 * so the notifications and the Live Update follow; with no timers it opens the app.
 *
 * Not an active tile: the system binds it whenever Quick Settings opens, so the minutes left are
 * read fresh each time. While it listens it follows the store and redraws once a minute; nothing
 * ticks while Quick Settings is closed. Callbacks run on the main thread, as KitchenTimers needs.
 */
class TimerTileService : TileService() {
    private val main = Handler(Looper.getMainLooper())
    private val changed: (TimerState) -> Unit = { show() }
    private val tick = Runnable { show() }
    private var listening = false

    override fun onStartListening() {
        super.onStartListening()
        if (!listening) KitchenTimers.store(this).listen(changed)
        listening = true
        show()
    }

    override fun onStopListening() {
        KitchenTimers.store(this).unlisten(changed)
        listening = false
        main.removeCallbacks(tick)
        super.onStopListening()
    }

    override fun onDestroy() {
        if (listening) KitchenTimers.store(this).unlisten(changed)
        listening = false
        main.removeCallbacks(tick)
        super.onDestroy()
    }

    /** Pause, resume and stop work on the lock screen too: a timer is not private. Opening the app unlocks first. */
    override fun onClick() {
        super.onClick()
        val saved = when (val tap = tileModel(KitchenTimers.state(this), System.currentTimeMillis()).tap) {
            TileTap.Open -> true.also { if (isLocked) unlockAndRun(::openApp) else openApp() }
            is TileTap.Toggle -> KitchenTimers.command(this) { state, now -> state.toggle(tap.id, now) }
            is TileTap.Stop -> KitchenTimers.command(this) { state, _ -> state.remove(tap.id) }
        }
        if (!saved) AppLog.w("TimerTile", "could not save the timer change")
        show()
    }

    /** The Intent overload throws from API 34 on; it runs only below that. */
    @SuppressLint("StartActivityAndCollapseDeprecated")
    private fun openApp() {
        val intent = appIntent(this)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startActivityAndCollapse(PendingIntent.getActivity(this, 0, intent, PendingIntent.FLAG_IMMUTABLE))
        } else {
            @Suppress("DEPRECATION")
            startActivityAndCollapse(intent)
        }
    }

    private fun show() {
        main.removeCallbacks(tick)
        val tile = qsTile ?: return
        val model = tileModel(KitchenTimers.state(this), System.currentTimeMillis())
        tile.state = if (model.active) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        tile.label = model.label ?: getString(R.string.tile_timer_label)
        tile.subtitle = when (val subtitle = model.subtitle) {
            TileSubtitle.None -> getString(R.string.tile_timer_none)
            TileSubtitle.Done -> getString(R.string.tile_timer_done)
            is TileSubtitle.Left -> resources.getQuantityString(R.plurals.tile_timer_left, subtitle.minutes, subtitle.minutes)
            is TileSubtitle.Paused -> resources.getQuantityString(R.plurals.tile_timer_paused, subtitle.minutes, subtitle.minutes)
        }
        tile.updateTile()
        if (listening) model.refreshIn?.let { main.postDelayed(tick, it) }
    }
}

/**
 * The tile's long-press (QS_TILE_PREFERENCES): the shown timer's cook page, as a tap on its
 * notification opens it, or the app with no timers. The system dismisses the keyguard first.
 */
class TimerTileOpenActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) {
            val timer = tileModel(KitchenTimers.state(this), System.currentTimeMillis()).timer
            // This activity has its own task; NEW_TASK finds the shell's, where CLEAR_TOP and SINGLE_TOP reuse it.
            startActivity(timer?.let { TimerTap.intent(this, it).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK) } ?: appIntent(this))
        }
        finish()
    }
}

/** The app as its launcher icon opens it: the running task comes forward, or startup begins. */
private fun appIntent(context: Context): Intent =
    (context.packageManager.getLaunchIntentForPackage(context.packageName) ?: Intent(context, LaunchActivity::class.java))
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
