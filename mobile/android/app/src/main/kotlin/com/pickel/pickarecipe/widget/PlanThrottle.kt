package com.pickel.pickarecipe.widget

/**
 * When the plan widget's on-demand refreshes run. Opening the app refreshes at most every
 * [FOREGROUND_MILLIS]; leaving it (its last activity stopped) refreshes too, since a planner
 * edit just made should reach the widget, but at most every [BACKGROUND_MILLIS]: a leave inside
 * that window waits for its end instead of being dropped, so the last edit still shows.
 */
object PlanThrottle {
    const val FOREGROUND_MILLIS = 15 * 60 * 1000L
    const val BACKGROUND_MILLIS = 60 * 1000L

    /** Whether an activity start at [now] refreshes, the last refresh having been asked for at [last]. */
    fun foregroundDue(last: Long?, now: Long): Boolean = last == null || now - last >= FOREGROUND_MILLIS

    /**
     * When a leave at [now] should refresh, [lastRun] being when the previous leave's refresh was
     * set to run: at once, at the end of the window, or at [lastRun] when that one is still
     * waiting (it will see this edit too).
     */
    fun backgroundRunAt(lastRun: Long?, now: Long): Long = when {
        lastRun == null -> now
        lastRun > now -> lastRun
        else -> maxOf(now, lastRun + BACKGROUND_MILLIS)
    }
}
