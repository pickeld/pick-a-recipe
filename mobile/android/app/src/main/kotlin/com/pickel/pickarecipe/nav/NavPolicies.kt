package com.pickel.pickarecipe.nav

/** Who takes the next back gesture. */
enum class BackOwner {
    /** The page's open overlay: a committed gesture sends `app/back`, a cancel nothing. */
    WEB_OVERLAY,

    /** The tab's child FragmentManager pops its top screen, following the gesture. */
    TAB_STACK,

    /** At another tab's root: back selects the home tab. */
    HOME_TAB,

    /** At the home tab's root: the system takes back and leaves the app. */
    SYSTEM,
}

fun backOwner(overlayOpen: Boolean, depth: Int, tab: String, homeTab: String): BackOwner = when {
    overlayOpen -> BackOwner.WEB_OVERLAY
    depth > 0 -> BackOwner.TAB_STACK
    tab != homeTab -> BackOwner.HOME_TAB
    else -> BackOwner.SYSTEM
}

/** Shows a toast once per key across every WebView, for [windowMs] after it was first shown. */
class ToastDeduper(private val windowMs: Long = 10_000, private val now: () -> Long) {
    private val shown = LinkedHashMap<String, Long>()

    fun shouldShow(key: String): Boolean {
        val time = now()
        shown.entries.removeAll { time - it.value >= windowMs }
        if (key in shown) return false
        shown[key] = time
        return true
    }
}

/**
 * Least-recently-shown retention of screen WebViews. A tab root is never
 * trimmed, nor is anything on screen; a trimmed screen keeps its URL and
 * scroll and reloads when shown again.
 */
class Retention<K>(private val cap: Int = 8) {
    private class Entry(val root: Boolean, var shownAt: Long, var loaded: Boolean = true)

    private val entries = LinkedHashMap<K, Entry>()
    private var clock = 0L

    fun loaded(key: K, root: Boolean) {
        val entry = entries.getOrPut(key) { Entry(root, ++clock) }
        entry.loaded = true
        entry.shownAt = ++clock
    }

    fun shown(key: K) {
        entries[key]?.shownAt = ++clock
    }

    fun removed(key: K) {
        entries.remove(key)
    }

    val loadedCount: Int get() = entries.values.count { it.loaded }

    /** Screens to unload so at most [cap] stay loaded, oldest first; all candidates when [all]. */
    fun trim(visible: Set<K>, all: Boolean = false): List<K> {
        val candidates = entries.filter { (key, entry) -> entry.loaded && !entry.root && key !in visible }
            .entries.sortedBy { it.value.shownAt }
        val excess = if (all) candidates.size else (loadedCount - cap).coerceAtLeast(0)
        return candidates.take(excess).map { it.key }.onEach { entries.getValue(it).loaded = false }
    }
}

/**
 * QA bug D: the screens of a tab's stack a push hides, in add order: every
 * one that still shows, so a stack that already shows two shows one again.
 * A screen on its way out (a pop's exit) is left to its animation.
 */
fun <T> coveredByPush(children: List<T>, hidden: (T) -> Boolean, removing: (T) -> Boolean): List<T> =
    children.filter { !hidden(it) && !removing(it) }

/**
 * QA bug D, diagnostics: what can make a root tab look like two pages, for
 * the "Stack" log line; empty when the screen is as expected. [pagesShown]
 * counts the app's pages outside a sheet, [webViewsShown] every WebView shown
 * in the activity's window, so one the app does not track shows as a gap.
 */
fun stackOddities(pagesShown: Int, webViewsShown: Int, standbyInWindow: Boolean, coverLeft: Boolean): List<String> = buildList {
    if (pagesShown > 1) add("$pagesShown pages shown")
    if (webViewsShown > pagesShown) add("${webViewsShown - pagesShown} untracked WebViews shown")
    if (standbyInWindow) add("standby in a window")
    if (coverLeft) add("splash cover left after its release")
}
