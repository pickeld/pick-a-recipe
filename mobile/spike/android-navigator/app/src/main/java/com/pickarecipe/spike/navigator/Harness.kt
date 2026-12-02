// P1-0 navigator spike only; never merged. The par_harness_status JSON in mobile/spike/README.md.
package com.pickarecipe.spike.navigator

import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import android.widget.TextView
import org.json.JSONObject

class BackCounts {
    var started = 0
    var progressed = 0
    var cancelled = 0
    var committed = 0
    var backSent = 0

    fun json(): JSONObject = JSONObject().put("started", started).put("progressed", progressed)
        .put("cancelled", cancelled).put("committed", committed).put("back_sent", backSent)
}

class ProbeCounts {
    var mainAccepted = 0
    var frameAccepted = 0
    var refused = 0

    fun json(): JSONObject = JSONObject().put("main_accepted", mainAccepted).put("frame_accepted", frameAccepted).put("refused", refused)
}

/** One push or presentation being timed: touch-up to the later of transition end and the target's visitRendered. */
class PendingSample(
    val tapNanos: Long,
    val path: String,
    val page: WebPage,
    val standbyMode: String?,
    val firstVisit: Boolean,
) {
    var transitionEnd: Long? = null
    var rendered: Long? = null
}

class Harness {
    var statusView: TextView? = null
    val back = BackCounts()
    val probe = ProbeCounts()
    val wire = sortedMapOf<String, Int>()
    var webviews = 0
    var rendererGone = 0
    var bridgeReady = 0
    var lastSample: JSONObject? = null
    var snapshot: () -> JSONObject = { JSONObject() }

    private var seq = 0
    private val handler = Handler(Looper.getMainLooper())
    private var queued = false

    /** Coalesces every change in one main-thread turn into one status update. */
    fun changed() {
        if (statusView == null || queued) return
        queued = true
        handler.post {
            queued = false
            statusView?.text = status().toString()
        }
    }

    fun status(): JSONObject = snapshot()
        .put("variant", VARIANT)
        .put("webviews", webviews)
        .put("renderer_gone", rendererGone)
        .put("bridge_ready", bridgeReady)
        .put("last_sample", lastSample)
        .put("back", back.json())
        .put("wire", JSONObject(wire as Map<*, *>))
        .put("probe", probe.json())

    fun record(sample: PendingSample) {
        val end = maxOf(sample.transitionEnd ?: return, sample.rendered ?: return)
        seq += 1
        lastSample = JSONObject()
            .put("seq", seq)
            .put("path", sample.path)
            .put("push_to_paint_ms", (end - sample.tapNanos) / 1e6)
            .put("transition_ms", (sample.transitionEnd!! - sample.tapNanos) / 1e6)
            .put("rendered_ms", (sample.rendered!! - sample.tapNanos) / 1e6)
            .put("first_visit", sample.firstVisit)
            .put("standby_used", sample.standbyMode != null)
            .put("standby_mode", sample.standbyMode)
        Log.i(TAG, "sample $lastSample")
        changed()
    }

    companion object {
        const val VARIANT = "android-navigator"
        private const val TAG = "ParHarness"

        fun now(): Long = if (Build.VERSION.SDK_INT >= 35) SystemClock.uptimeNanos() else SystemClock.uptimeMillis() * 1_000_000
    }
}
