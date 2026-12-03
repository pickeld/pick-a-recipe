package com.pickel.pickarecipe.nav.feel

/** What a screen's pull-to-refresh asks of the navigator. */
interface RefreshHost {
    /** `pull_to_refresh_enabled` of the path configuration rule for [path]. */
    fun pullToRefresh(path: String): Boolean
}

/**
 * What the pull decision needs to know about the page, at the touch and again
 * right before the `refresh` emit.
 */
data class PullState(
    /** The route's `pull_to_refresh_enabled`. */
    val routeAllows: Boolean,
    /** The page can take an unsolicited `refresh` emit (WebPage.canEmit). */
    val canEmit: Boolean,
    /** A web sheet or dialog is open; its own content scrolls, so a pull belongs to it. */
    val overlayOpen: Boolean,
    /** The document's vertical scroll; the SPA scrolls the document in app mode (app-shell.tsx). */
    val scrollY: Int,
    /** The page's view is still in this screen's frame, and the screen is shown. */
    val ownsPage: Boolean,
)

object RefreshGate {
    /** True when a downward drag on this page starts a refresh instead of scrolling the page. */
    fun canPull(state: PullState): Boolean =
        state.routeAllows && state.canEmit && !state.overlayOpen && state.scrollY <= 0 && state.ownsPage
}

/** Cancels a scheduled callback. */
fun interface Cancel {
    fun cancel()
}

/** Schedules [action] after [delayMs]; the Android side posts it on the main looper. */
fun interface Scheduler {
    fun schedule(delayMs: Long, action: () -> Unit): Cancel
}

/**
 * One refresh at a time: [start] sends the bridge `refresh` event and keeps
 * the spinner until the page's `refreshDone` or [TIMEOUT_MS], whichever is first.
 * [onStop] runs exactly once per started refresh.
 */
class RefreshSession(private val scheduler: Scheduler, private val onStop: () -> Unit) {
    var active = false
        private set
    private var timeout: Cancel? = null

    /**
     * Returns false, and stops at once, when the page could not take the event.
     * [allowed] is the gate read right before the emit: SwipeRefreshLayout calls
     * its listener after the settle animation, when the page may have scrolled,
     * opened an overlay, left the screen or lost its rule. Then nothing is sent.
     */
    fun start(allowed: () -> Boolean = { true }, send: () -> Boolean): Boolean {
        if (!allowed()) {
            cancel()
            onStop()
            return false
        }
        if (active) return true
        if (!send()) {
            onStop()
            return false
        }
        active = true
        timeout = scheduler.schedule(TIMEOUT_MS) { finish() }
        return true
    }

    /** The page's `refreshDone`; ignored when no refresh is running. */
    fun done() = finish()

    /** The screen went away; the spinner goes with it, so no [onStop]. */
    fun cancel() {
        timeout?.cancel()
        timeout = null
        active = false
    }

    private fun finish() {
        if (!active) return
        cancel()
        onStop()
    }

    companion object {
        /** A page that never answers (crashed, reloaded, old web build) cannot hold the spinner longer. */
        const val TIMEOUT_MS = 10_000L
    }
}
