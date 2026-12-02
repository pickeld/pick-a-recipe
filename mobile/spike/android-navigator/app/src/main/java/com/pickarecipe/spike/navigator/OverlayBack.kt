// P1-0 navigator spike only; never merged.
package com.pickarecipe.spike.navigator

import android.util.Log
import androidx.activity.BackEventCompat
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback

/**
 * Takes back while the visible page reports `overlayState {open: true}`. Only a
 * committed gesture sends `app/back`; a cancel sends nothing. Stack pops stay
 * with the fragment back stacks.
 */
class OverlayBack(
    private val activity: ComponentActivity,
    private val harness: Harness,
    private val sendBack: () -> Boolean,
) {
    private val callback = object : OnBackPressedCallback(false) {
        override fun handleOnBackStarted(backEvent: BackEventCompat) {
            harness.back.started++
            Log.i(TAG, "overlay back started edge=${backEvent.swipeEdge}")
            harness.changed()
        }

        override fun handleOnBackProgressed(backEvent: BackEventCompat) {
            harness.back.progressed++
            harness.changed()
        }

        override fun handleOnBackCancelled() {
            harness.back.cancelled++
            Log.i(TAG, "overlay back cancelled")
            harness.changed()
        }

        override fun handleOnBackPressed() {
            harness.back.committed++
            val sent = sendBack()
            if (sent) harness.back.backSent++
            Log.i(TAG, "overlay back committed sent=$sent")
            harness.changed()
        }
    }

    fun update(open: Boolean) {
        if (open == callback.isEnabled) return
        callback.isEnabled = open
        if (open) raise()
    }

    /** Child fragment managers register their callbacks after this one; re-adding puts it back on top. */
    fun raise() {
        if (!callback.isEnabled) return
        callback.remove()
        activity.onBackPressedDispatcher.addCallback(activity, callback)
    }

    private companion object {
        const val TAG = "OverlayBack"
    }
}
