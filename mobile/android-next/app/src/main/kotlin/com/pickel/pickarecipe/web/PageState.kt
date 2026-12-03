package com.pickel.pickarecipe.web

import kotlin.math.abs

/**
 * When one document can take unsolicited emits: after onPageFinished and its
 * first `visitRendered`. Not `visitStarted`: `native-navigation-host.tsx` posts
 * it from a layout effect, before the effect that installs `navigate`.
 * Events queued before then go out once it is ready, each once.
 */
class DocumentGate {
    private var finished = false
    private var rendered = false
    private val queued = LinkedHashSet<String>()

    val ready: Boolean get() = finished && rendered

    /** onPageFinished; returns the queued events to send now. */
    fun finished(): List<String> = becomes { finished = true }

    /** `visitRendered`; returns the queued events to send now. */
    fun rendered(): List<String> = becomes { rendered = true }

    /** False when ready: send it now instead. */
    fun queue(event: String): Boolean {
        if (ready) return false
        queued += event
        return true
    }

    /** A new document: nothing it missed applies to it. */
    fun reset() {
        finished = false
        rendered = false
        queued.clear()
    }

    private fun becomes(change: () -> Unit): List<String> {
        val was = ready
        change()
        if (was || !ready) return emptyList()
        return queued.toList().also { queued.clear() }
    }
}

/**
 * Whether the document's own overlay is open, as its last `overlayState` said.
 * Whatever clears the document (a renderer death, a parked screen, a new load)
 * closes it too, and [closed] runs so the shell takes Back back: the overlay's
 * callback must not keep eating Back for a document that is gone.
 */
class OverlayState(private val closed: () -> Unit) {
    var open = false
        private set

    /** `overlayState`; the host recomputes Back from that message itself. */
    fun reported(value: Boolean) {
        open = value
    }

    /** The document is gone. */
    fun reset() {
        if (!open) return
        open = false
        closed()
    }
}

/**
 * How the main-frame load since [loading] went. WebView finishes aborted
 * requests and error pages too, so it went well only when a document
 * committed after it and no main-frame error came for it.
 */
class MainFrameLoad {
    private var committed = false
    private var failed = false

    val ok: Boolean get() = committed && !failed

    fun loading() {
        committed = false
        failed = false
    }

    fun committed() {
        committed = true
    }

    /** An HTTP error or a network error; nothing later in this load is good. */
    fun failed() {
        failed = true
    }
}

/**
 * A saved scroll offset the page may not be tall enough for yet, such as while
 * only its skeleton is on screen or its data is slow. Each [tick] follows one
 * attempt to scroll; a touch or another document drops it sooner (WebPage).
 */
class ScrollRestore(val y: Int, private val startedAt: Long, private val capMs: Long = 15_000) {
    /** True when done: [current] reached [y], or [capMs] has passed since [startedAt]. */
    fun tick(current: Int, now: Long): Boolean = abs(current - y) <= 1 || now - startedAt >= capMs
}
