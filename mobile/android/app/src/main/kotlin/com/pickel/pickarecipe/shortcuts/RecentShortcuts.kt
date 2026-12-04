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

    /** Makes [shortcuts] the recipe shortcuts, replacing the earlier ones. */
    fun publish(shortcuts: List<RecipeShortcut>)

    /** Removes every recipe shortcut, and disables the pinned ones. */
    fun clear()
}

/**
 * Feature wave 1: the recently cooked recipes as dynamic launcher shortcuts. A cheap pull of the
 * cook log when an activity starts, at most every [REFRESH_MILLIS] per session; a session's end
 * ([ended]) clears them. Publishing and clearing share one lock, and a publish checks the session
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
        val now = clock()
        synchronized(this) {
            val previous = last
            if (previous != null && previous.first == who && now - previous.second < REFRESH_MILLIS) return null
            last = who to now
        }
        return scope.launch { refresh(who) }
    }

    private suspend fun refresh(who: ShortcutOwner) {
        val slots = recipeSlots(sink.maxPerActivity())
        val recipes = if (slots == 0) emptyList() else cookLog.recent(who.server, slots) ?: return
        lock.withLock {
            if (owner() != who) return
            sink.publish(recipeShortcuts(recipes, who))
        }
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
