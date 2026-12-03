package com.pickel.pickarecipe.cook

import java.net.URI
import java.net.URISyntaxException

/**
 * P2-6: the `wakeLock.set` leases each page holds, with the path each was taken on.
 * A page loses its leases when its document goes, and a lease when the page leaves its path.
 */
class WakeLeases<P : Any> {
    private val byPage = LinkedHashMap<P, MutableMap<String, String>>()

    /** True while any page holds a lease. */
    val held: Boolean get() = byPage.isNotEmpty()

    fun take(page: P, leaseId: String, path: String) {
        byPage.getOrPut(page) { LinkedHashMap() }[leaseId] = path
    }

    fun release(page: P, leaseId: String) = edit(page) { it.remove(leaseId) }

    /** [page]'s document is gone: a reload, a new document, or the WebView itself. */
    fun drop(page: P) {
        byPage.remove(page)
    }

    /** [page] now shows [path]; a lease taken on another path ends with that visit. */
    fun visited(page: P, path: String) = edit(page) { leases -> leases.values.removeAll { it != path } }

    fun clear() = byPage.clear()

    private fun edit(page: P, change: (MutableMap<String, String>) -> Unit) {
        val leases = byPage[page] ?: return
        change(leases)
        if (leases.isEmpty()) byPage.remove(page)
    }

    companion object {
        /** The path of [url], without query or fragment: `?servings=2` is the same cook page. */
        fun pathOf(url: String?): String = try {
            URI(url.orEmpty()).rawPath.orEmpty()
        } catch (e: URISyntaxException) {
            ""
        }
    }
}

/** The window keeps the screen on only while a lease is held and the app is on screen. */
fun keepScreenOn(held: Boolean, started: Boolean): Boolean = held && started

/** A `wakeLock.set` payload: `enabled` and a non-empty `leaseId`, or null. */
data class WakeLockRequest(val enabled: Boolean, val leaseId: String)
