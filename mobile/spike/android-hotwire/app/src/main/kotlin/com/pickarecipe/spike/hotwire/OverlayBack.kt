// P1-0 navigator spike only; never merged. Scenario: predictive_back (mobile/spike/shared/scenarios.json).
package com.pickarecipe.spike.hotwire

import android.util.Log
import androidx.activity.BackEventCompat
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import org.json.JSONObject

/**
 * Consumes back while the web overlay is open, ahead of Hotwire's pop callback.
 * Only a committed gesture sends `app/back`; a cancel never does.
 */
class OverlayBack(
    private val activity: ComponentActivity,
    private val sendBack: () -> Boolean,
    private val onChange: () -> Unit,
) : OnBackPressedCallback(false) {
    private var started = 0
    private var progressed = 0
    private var cancelled = 0
    private var committed = 0
    private var backSent = 0

    /** Follows the visible WebView's overlayState. */
    fun overlayChanged(open: Boolean) {
        if (open && !isEnabled) {
            // The dispatcher asks the most recently added callback first. Hotwire
            // and the navigation hosts add theirs during startup, so re-add ours
            // now to be sure it outranks them while the overlay is open.
            remove()
            activity.onBackPressedDispatcher.addCallback(activity, this)
        }
        isEnabled = open
    }

    override fun handleOnBackStarted(backEvent: BackEventCompat) {
        started++
        Log.i(TAG, "start edge=${backEvent.swipeEdge} progress=${backEvent.progress}")
        onChange()
    }

    override fun handleOnBackProgressed(backEvent: BackEventCompat) {
        progressed++
        Log.v(TAG, "progress ${backEvent.progress}")
        onChange()
    }

    override fun handleOnBackCancelled() {
        cancelled++
        Log.i(TAG, "cancel")
        onChange()
    }

    override fun handleOnBackPressed() {
        committed++
        // Until the web confirms overlayState {open: false}, a second gesture
        // must pop the screen rather than send another back.
        isEnabled = false
        val sent = sendBack()
        if (sent) backSent++
        Log.i(TAG, "commit back_sent=$sent")
        onChange()
    }

    fun toJson(): JSONObject = JSONObject()
        .put("started", started)
        .put("progressed", progressed)
        .put("cancelled", cancelled)
        .put("committed", committed)
        .put("back_sent", backSent)

    private companion object {
        const val TAG = "PAR_BACK"
    }
}
