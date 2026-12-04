package com.pickel.pickarecipe.main

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** What a MainActivity start does, decided before it touches any WebView. */
sealed interface ShellStart {
    /** No per-account profiles on this WebView: nothing loads, so nothing lands in the default profile. */
    data object UpdateWebView : ShellStart

    /** No server, or no signed-in session for it with a profile: LaunchActivity restores or signs in first. */
    data object Relaunch : ShellStart

    data class Run(val server: String, val profile: String) : ShellStart
}

fun shellStart(server: String?, sessionServer: String?, profile: String?, multiProfile: Boolean): ShellStart = when {
    server == null -> ShellStart.Relaunch
    !multiProfile -> ShellStart.UpdateWebView
    profile == null || sessionServer != server -> ShellStart.Relaunch
    else -> ShellStart.Run(server, profile)
}

/** Root `app` events the web sends this build. */
val ROOT_EVENTS = setOf("visitProposed", "visitStarted", "visitRendered", "visitCompleted", "overlayState", "auth.expired", "refreshDone")

/**
 * The one reply to a root `app` message. `bridge.ts` gives `post()` and
 * `send()` messages alike an id, and drops a reply nobody waits for, so every
 * message gets one; only an awaited `send()` sees it.
 */
fun rootReply(event: String): JsonObject =
    if (event in ROOT_EVENTS) JsonObject(emptyMap()) else buildJsonObject { put("error", "unsupported") }

/**
 * One recovery per burst of `auth.expired`. The first screen to report asks
 * the session gate and loads its answer in itself; screens that report
 * meanwhile wait, and reload their own URL once that load lands, without an
 * error, on the content path (onPageFinished, so a hidden screen that never
 * paints still completes it). A burst that hasn't landed within [timeoutMs] is
 * dropped, so a later expiry starts a new one, and the old gate call's result
 * is ignored. When the gate has nothing, the burst needs
 * a sign-in: nothing reloads until one really happens. The expired path
 * itself is never reloaded before a sign-in. While the native session is
 * still current, the caller ends the burst with [failed] instead and offers a
 * retry, so a burst never waits for a sign-in that can't come.
 */
class AuthRecovery<K>(private val timeoutMs: Long = 10_000, private val now: () -> Long) {
    enum class Step { RECOVER, WAIT, SIGN_IN }

    private enum class State { IDLE, GATE, LOADING, SIGN_IN }

    private var state = State.IDLE
    private var origin: K? = null
    private val waiting = LinkedHashSet<K>()
    private var landings = emptySet<String>()
    private var since = 0L

    /** The id of the latest [Step.RECOVER]; its gate call's result applies only while [isCurrent]. */
    var attempt = 0
        private set

    fun expired(key: K): Step {
        if ((state == State.GATE || state == State.LOADING) && now() - since >= timeoutMs) finish(withOrigin = false)
        return when (state) {
            State.IDLE -> {
                origin = key
                attempt++
                enter(State.GATE)
                Step.RECOVER
            }
            // The gate's load didn't hold: no second gate call in the same burst.
            State.LOADING -> if (key == origin) Step.SIGN_IN.also { enter(State.SIGN_IN) } else Step.WAIT.also { waiting += key }
            else -> Step.WAIT.also { if (key != origin) waiting += key }
        }
    }

    /** False once a timeout dropped [attempt] or a later one started: its gate result must change nothing. */
    fun isCurrent(attempt: Int): Boolean = attempt == this.attempt && state == State.GATE

    /**
     * The gate's load went into the origin; it lands when the origin finishes
     * one of [landings]. Returns screens to reload now if the origin is already gone.
     */
    fun gateLoaded(landings: Set<String>): Set<K> {
        if (state != State.GATE) return emptySet()
        if (origin == null) return finish(withOrigin = false)
        this.landings = landings
        enter(State.LOADING)
        return emptySet()
    }

    /** The gate waits [ms] for a 429's Retry-After, and shows it: no timeout before that is over. */
    fun gateWaiting(ms: Long) {
        if (state == State.GATE) since = now() + ms
    }

    /**
     * The gate couldn't reconnect, or its load didn't hold, while the native
     * session is still current: the burst ends, so a later expiry starts a new
     * one. Returns its screens, origin first, for the caller's Retry to reload.
     */
    fun failed(): Set<K> = if (state == State.GATE || state == State.SIGN_IN) finish(withOrigin = true) else emptySet()

    /** The gate had nothing; true when the caller should show that sign-in is needed. */
    fun gateEmpty(): Boolean = (state == State.GATE).also { if (it) enter(State.SIGN_IN) }

    /**
     * [key] finished loading [url]; returns the screens that waited when that
     * is the origin landing. Not when the load was aborted or failed ([ok] false).
     */
    fun finished(key: K, url: String, ok: Boolean): Set<K> =
        if (ok && state == State.LOADING && key == origin && url in landings) finish(withOrigin = false) else emptySet()

    /** A sign-in came back; after a real one every screen of the burst reloads, otherwise none and it still waits. */
    fun signInFinished(signedIn: Boolean): Set<K> =
        if (state == State.SIGN_IN && signedIn) finish(withOrigin = true) else emptySet()

    /** [key]'s page is gone; returns screens to reload when that ends the burst. */
    fun removed(key: K): Set<K> {
        waiting -= key
        if (key != origin) return emptySet()
        origin = null
        return if (state == State.LOADING) finish(withOrigin = false) else emptySet()
    }

    private fun enter(next: State) {
        state = next
        since = now()
    }

    private fun finish(withOrigin: Boolean): Set<K> {
        val reload = LinkedHashSet<K>()
        if (withOrigin) origin?.let(reload::add)
        reload += waiting
        waiting.clear()
        origin = null
        landings = emptySet()
        state = State.IDLE
        return reload
    }
}

/**
 * Snackbars one at a time: the next waits until the one on screen is
 * dismissed, so a second toast never replaces an unread error. A key already
 * showing or waiting is dropped.
 */
class ToastQueue<T>(private val keyOf: (T) -> String) {
    private var current: T? = null
    private val waiting = ArrayDeque<T>()

    /** The toast to show now, or null when it waits or is a duplicate. */
    fun offer(toast: T): T? {
        val key = keyOf(toast)
        if (current?.let(keyOf) == key || waiting.any { keyOf(it) == key }) return null
        if (current != null) {
            waiting.addLast(toast)
            return null
        }
        current = toast
        return toast
    }

    /** The one on screen was dismissed; returns the next to show. */
    fun dismissed(): T? = waiting.removeFirstOrNull().also { current = it }

    /** P3-1: [key] no longer applies. Drops it from the queue; true when it is the one on screen, which the caller dismisses. */
    fun withdraw(key: String): Boolean {
        waiting.removeAll { keyOf(it) == key }
        return current?.let(keyOf) == key
    }
}
