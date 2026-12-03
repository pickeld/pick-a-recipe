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
 * A saved scroll offset the page may not be tall enough for yet, such as while
 * only its skeleton is on screen. Each [tick] follows one attempt to scroll.
 */
class ScrollRestore(val y: Int, private var attempts: Int = 20) {
    /** True when done: [current] reached [y], or that was the last attempt. */
    fun tick(current: Int): Boolean = abs(current - y) <= 1 || --attempts <= 0
}
