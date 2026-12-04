package com.pickel.pickarecipe.timers

import android.app.KeyguardManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.compose.setContent
import androidx.appcompat.app.AppCompatActivity
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.ui.theme.PickARecipeTheme

/**
 * The ring's full-screen intent: when a timer ends with the screen off or locked, this screen
 * turns it on over the lock screen with Stop and Open cook mode. Stop dismisses the ended timer, as
 * the chip's Dismiss does, so cook mode no longer lists it at 0:00; swiping the notification away
 * only silences it. Stop then moves on to any other timer still ringing. Open asks to
 * dismiss the keyguard first, then opens cook mode as a tap on the notification would. It closes
 * by itself once no timer rings (stopped, removed, restarted, or its notification swiped away).
 */
class TimerRingActivity : AppCompatActivity() {
    private var timer by mutableStateOf<KitchenTimer?>(null)

    /** The timer the latest full-screen intent named; shown first while it rings. */
    private var preferred: String? = null

    /** Rings this screen silenced: their notifications may still be listed for a moment. */
    private val silenced = mutableSetOf<String>()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        setContent {
            PickARecipeTheme {
                timer?.let { RingScreen(it, onStop = ::stop, onOpen = ::open) }
            }
        }
        preferred = intent?.getStringExtra(EXTRA_ID)
        load()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        preferred = intent.getStringExtra(EXTRA_ID)
        load()
    }

    override fun onResume() {
        super.onResume()
        load()
    }

    /** Shows a timer that still rings, the named one first; closes when none does. */
    private fun load() {
        val sounding = TimerNotices.ringing(this) - silenced
        val ringing = ringingTimer(KitchenTimers.state(this), preferred, sounding)
        if (ringing == null) finish() else timer = ringing
    }

    private fun silence(ringing: KitchenTimer) {
        TimerNotices.silence(this, ringing.id)
        silenced += ringing.id
    }

    /**
     * Dismisses this ended timer, which also silences its ring, then shows the next one that still
     * sounds, if any. When the list can't be saved, the ring is still silenced.
     */
    private fun stop() {
        timer?.let { ringing ->
            KitchenTimers.command(this) { state, _ -> state.remove(ringing.id) }
            silence(ringing)
        }
        load()
    }

    private fun open() {
        val ringing = timer ?: return finish()
        val keyguard = getSystemService(KeyguardManager::class.java)
        val go = {
            silence(ringing)
            // This screen has its own task; NEW_TASK finds the shell's, where CLEAR_TOP and SINGLE_TOP reuse it.
            startActivity(TimerTap.intent(this, ringing).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            finish()
        }
        if (!keyguard.isKeyguardLocked) return go()
        keyguard.requestDismissKeyguard(
            this,
            object : KeyguardManager.KeyguardDismissCallback() {
                override fun onDismissSucceeded() = go()
            },
        )
    }

    companion object {
        private const val EXTRA_ID = "com.pickel.pickarecipe.timers.RING_ID"

        fun pending(context: Context, timer: KitchenTimer): PendingIntent = PendingIntent.getActivity(
            context,
            0,
            Intent(context, TimerRingActivity::class.java)
                .setData("par-timer-ring:${Uri.encode(timer.id)}".toUri())
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_USER_ACTION)
                .putExtra(EXTRA_ID, timer.id),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
    }
}

/**
 * The timer to show: a done timer whose ring still sounds ([sounding] ids), [preferred] first,
 * else the one that ended first; null when none rings.
 */
fun ringingTimer(state: TimerState, preferred: String?, sounding: Set<String>): KitchenTimer? {
    val ringing = state.timers.filter { it.done && it.id in sounding }
    return ringing.firstOrNull { it.id == preferred } ?: ringing.minByOrNull { it.endsAt }
}

@Composable
private fun RingScreen(timer: KitchenTimer, onStop: () -> Unit, onOpen: () -> Unit) {
    Surface(Modifier.fillMaxSize()) {
        Column(
            Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(
                stringResource(R.string.timers_done_title, timer.label),
                style = MaterialTheme.typography.headlineMedium,
                textAlign = TextAlign.Center,
            )
            if (timer.recipe.isNotEmpty()) {
                Text(timer.recipe, style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center)
            }
            Button(onStop, Modifier.fillMaxWidth().padding(top = 24.dp)) { Text(stringResource(R.string.timers_ring_stop)) }
            OutlinedButton(onOpen, Modifier.fillMaxWidth()) { Text(stringResource(R.string.timers_ring_open)) }
        }
    }
}
