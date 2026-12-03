package com.pickel.pickarecipe.main

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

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
 * the session gate; screens that report meanwhile wait, and reload their own
 * URL once it has rendered again. When the gate has nothing, native sign-in
 * opens once for all of them and they reload after it. A burst within
 * [cooldownMs] of the last sign-in asks first instead of opening it again.
 * The expired path itself is never reloaded before a sign-in.
 */
class AuthRecovery<K>(private val cooldownMs: Long = 30_000, private val now: () -> Long) {
    enum class Step { RECOVER, WAIT, SIGN_IN, ASK }

    private enum class State { IDLE, GATE, LOADING, SIGNING_IN, ASKING }

    private var state = State.IDLE
    private var origin: K? = null
    private val waiting = LinkedHashSet<K>()
    private var signedInAt: Long? = null

    fun expired(key: K): Step = when (state) {
        State.IDLE -> if (signedInAt?.let { now() - it < cooldownMs } == true) {
            waiting += key
            state = State.ASKING
            Step.ASK
        } else {
            origin = key
            state = State.GATE
            Step.RECOVER
        }
        // The gate's load didn't hold: no second gate call in the same burst.
        State.LOADING -> if (key == origin) Step.SIGN_IN.also { state = State.SIGNING_IN } else Step.WAIT.also { waiting += key }
        else -> Step.WAIT.also { if (key != origin) waiting += key }
    }

    /** The gate's load went into the origin; returns screens to reload now if the origin is already gone. */
    fun gateLoaded(): Set<K> {
        if (state != State.GATE) return emptySet()
        if (origin == null) return finish(withOrigin = false)
        state = State.LOADING
        return emptySet()
    }

    /** The gate had nothing; true when the caller should open native sign-in. */
    fun gateEmpty(): Boolean = (state == State.GATE).also { if (it) state = State.SIGNING_IN }

    /** The user took the prompt's sign-in action; true when the caller should open it. */
    fun askAccepted(): Boolean = (state == State.ASKING).also { if (it) state = State.SIGNING_IN }

    /** The prompt went away unanswered: the screens keep what they show. */
    fun askIgnored() {
        if (state == State.ASKING) finish(withOrigin = false)
    }

    /** Returns the screens that waited for the origin's recovered document. */
    fun rendered(key: K): Set<K> =
        if (state == State.LOADING && key == origin) finish(withOrigin = false) else emptySet()

    /** Native sign-in came back; after a sign-in every screen of the burst reloads, otherwise none. */
    fun signInFinished(signedIn: Boolean): Set<K> {
        if (state != State.SIGNING_IN) return emptySet()
        signedInAt = now()
        return finish(withOrigin = true).takeIf { signedIn }.orEmpty()
    }

    /** [key]'s page is gone; returns screens to reload when that ends the burst. */
    fun removed(key: K): Set<K> {
        waiting -= key
        if (key != origin) return emptySet()
        origin = null
        return if (state == State.LOADING) finish(withOrigin = false) else emptySet()
    }

    private fun finish(withOrigin: Boolean): Set<K> {
        val reload = LinkedHashSet<K>()
        if (withOrigin) origin?.let(reload::add)
        reload += waiting
        waiting.clear()
        origin = null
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
}
