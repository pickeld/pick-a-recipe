package com.pickel.pickarecipe.shortcuts

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** `GET /api/kitchen/cook-log` under the Bearer session. */
fun interface CookLog {
    /** The newest distinct recipes, at most [max]; null when there was no usable answer. */
    suspend fun recent(server: String, max: Int): List<RecentRecipe>?
}

/** The system's shortcut list, as this app changes it. */
interface ShortcutSink {
    /** The launcher's limit per activity. */
    fun maxPerActivity(): Int

    /**
     * Makes [shortcuts] the recipe shortcuts, replacing the earlier ones, and turns back on every
     * pinned recipe shortcut of [owner]'s account ([toReenable]), not only the published ones.
     */
    fun publish(shortcuts: List<RecipeShortcut>, owner: ShortcutOwner)

    /** Removes every recipe shortcut, and disables the pinned ones. */
    fun clear()
}

/**
 * Feature wave 1: the recently cooked recipes as dynamic launcher shortcuts. A cheap pull of the
 * cook log when an activity starts, at most every [REFRESH_MILLIS] per session; a session's end
 * ([ended]) clears them. Only a pull that got an answer counts toward that wait, so a start
 * while offline tries again on the next one. Publishing and clearing share one lock, and a publish checks the session
 * it fetched for is still [owner], so a fetch that ends after a sign-out publishes nothing.
 */
class RecentShortcuts(
    private val cookLog: CookLog,
    private val sink: ShortcutSink,
    private val scope: CoroutineScope,
    private val owner: () -> ShortcutOwner?,
    private val clock: () -> Long,
) {
    private val lock = Mutex()
    private var last: Pair<ShortcutOwner, Long>? = null

    fun foregrounded(): Job? {
        val who = owner() ?: return null
        val stamp = who to clock()
        val previous: Pair<ShortcutOwner, Long>?
        synchronized(this) {
            previous = last
            if (previous != null && previous.first == who && stamp.second - previous.second < REFRESH_MILLIS) return null
            last = stamp // holds off a second start while this pull runs
        }
        return scope.launch {
            if (!refresh(who)) synchronized(this@RecentShortcuts) { if (last === stamp) last = previous }
        }
    }

    /** False when the cook log gave no usable answer. */
    private suspend fun refresh(who: ShortcutOwner): Boolean {
        val slots = recipeSlots(sink.maxPerActivity())
        val recipes = if (slots == 0) emptyList() else cookLog.recent(who.server, slots) ?: return false
        lock.withLock {
            if (owner() == who) sink.publish(recipeShortcuts(recipes, who), who)
        }
        return true
    }

    /** The session ended, or the server changed: the recipe shortcuts go. */
    fun ended(): Job = scope.launch {
        lock.withLock {
            synchronized(this@RecentShortcuts) { last = null }
            sink.clear()
        }
    }

    companion object {
        const val REFRESH_MILLIS = 15 * 60 * 1000L
    }
}
