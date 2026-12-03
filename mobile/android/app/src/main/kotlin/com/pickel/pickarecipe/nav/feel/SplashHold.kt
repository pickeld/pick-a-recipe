package com.pickel.pickarecipe.nav.feel

/**
 * How long the launch splash stays up: until the first screen's
 * `visitRendered`, never more than [capMs] after it started. Times are
 * `SystemClock.elapsedRealtime()` milliseconds; the class itself is pure.
 */
class SplashHold(private val capMs: Long = CAP_MS) {
    private var startedAt: Long? = null
    private var released = false

    /** Starts the budget once; later calls (a recreated activity) keep the first start. */
    fun start(now: Long) {
        if (startedAt == null) startedAt = now
    }

    /** A new budget: a fresh launch, so what comes next is a fresh wait. */
    fun restart(now: Long) {
        startedAt = now
        released = false
    }

    /** The launch showed its own UI: the system splash is done. */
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
     * The one deadline LaunchActivity hands MainActivity's cover. While only
     * the system splash has been on screen it is the launch budget's own end,
     * already passed if the splash timed out, so the budget is never spent
     * twice. Once launch UI was shown, what follows is a new wait: [now] + cap.
     */
    fun handOffDeadline(now: Long): Long {
        val start = startedAt
        return if (released || start == null) now + capMs else start + capMs
    }

    companion object {
        const val CAP_MS = 4_000L

        /** One per process: LaunchActivity's system splash. */
        val launch = SplashHold()

        /**
         * Milliseconds the cover still holds for [deadline]: 0 once it passed,
         * or when it lies more than [capMs] ahead (a deadline from another boot).
         */
        fun coverMs(deadline: Long, now: Long, capMs: Long = CAP_MS): Long {
            val left = deadline - now
            return if (left in 1..capMs) left else 0
        }

        /** Whether the cover swallows a touch: never once released (fading) or past the deadline. */
        fun coverIntercepts(released: Boolean, deadline: Long, now: Long): Boolean =
            !released && coverMs(deadline, now) > 0
    }
}
