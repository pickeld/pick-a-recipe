package com.pickel.pickarecipe.nav.feel

/**
 * How long the launch splash stays up: until the first screen's
 * `visitRendered`, never more than [capMs] after it started. Times are
 * `SystemClock.elapsedRealtime()` milliseconds; the class itself is pure.
 */
class SplashHold(private val capMs: Long = CAP_MS) {
    private var startedAt: Long? = null
    private var released = false

    /** Starts the budget once; later calls keep the first start. */
    fun start(now: Long) {
        if (startedAt == null) startedAt = now
    }

    /** A new budget: the user saw a screen, so what comes next is a fresh wait. */
    fun restart(now: Long) {
        startedAt = now
        released = false
    }

    /** The first screen rendered, or the launch showed its own UI. */
    fun release() {
        released = true
    }

    fun holding(now: Long): Boolean = remaining(now) > 0

    /** Milliseconds left before the cap drops the splash; 0 once released or never started. */
    fun remaining(now: Long): Long {
        val start = startedAt ?: return 0
        if (released) return 0
        return (capMs - (now - start)).coerceIn(0, capMs)
    }

    /**
     * Continues the launch's budget when the splash is still up at handoff,
     * otherwise starts a fresh one. Returns the milliseconds to hold for.
     */
    fun handOff(now: Long): Long {
        if (!holding(now)) restart(now)
        return remaining(now)
    }

    companion object {
        const val CAP_MS = 4_000L

        /** One per process: LaunchActivity starts it, MainActivity's cover ends it. */
        val launch = SplashHold()
    }
}
