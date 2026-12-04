package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.auth.SessionSnapshot
import com.pickel.pickarecipe.diagnostics.AppLog
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.launch

/**
 * Who is signed in, for [watchSessionEnds]: the selected server and the generation its session
 * was installed or restored under. Null when nobody is, or the stored session belongs to another
 * server than the selected one (a server switch). A token rotation keeps the generation, so it
 * keeps the key.
 */
internal fun SessionSnapshot.signedInKey(): Pair<String, Long>? =
    server?.takeIf { session?.server == it }?.let { it to generation }

/**
 * Calls [ended] once each time the signed-in session seen on [states] stops being the current one:
 * a sign-out or expiry (no session any more), a server switch (the session is not the selected
 * server's), or a new generation (a sign-in over it, or a reload that replaced it). Nothing fires
 * for the first state, nor while nobody was signed in: a restore at process start is a start,
 * not an end. Repeated or unrelated emissions with the same key fire nothing. [started] runs each
 * time a signed-in key appears (a sign-in, a sign-in over a held session, or the stored one restored).
 */
suspend fun watchSessionEnds(states: Flow<SessionSnapshot>, ended: () -> Unit, started: () -> Unit = {}) {
    var last: Pair<String, Long>? = null
    states.collect { state ->
        val now = state.signedInKey()
        if (last != null && now != last) ended()
        // After [ended], in the same collector: what a start sets up is never undone by the end before it.
        if (now != null && now != last) started()
        last = now
    }
}

/**
 * The process's session hooks: one collector, [start]ed once, and any number of listeners. A
 * listener is a plain function, called on the collector's coroutine: it must not block, and work
 * that suspends is launched by the listener in a scope of its own. A listener that throws is
 * logged and never stops the others or the collector.
 */
class SessionEnds {
    private val listeners = CopyOnWriteArrayList<() -> Unit>()
    private val startListeners = CopyOnWriteArrayList<() -> Unit>()
    private val started = AtomicBoolean(false)

    /** [listener] runs each time a session ends, before the start of any session that replaces it. */
    fun add(listener: () -> Unit) {
        listeners += listener
    }

    /** [listener] runs each time a session starts, after the end of the one it replaced. */
    fun addStart(listener: () -> Unit) {
        startListeners += listener
    }

    /** Starts collecting [states] in [scope]; later calls do nothing. */
    fun start(scope: CoroutineScope, states: Flow<SessionSnapshot>) {
        if (!started.compareAndSet(false, true)) return
        scope.launch { watchSessionEnds(states, { notifyAll(listeners) }, { notifyAll(startListeners) }) }
    }

    private fun notifyAll(listeners: List<() -> Unit>) {
        for (listener in listeners) {
            try {
                listener()
            } catch (e: Exception) {
                AppLog.w("SessionEnds", "a session listener failed", e)
            }
        }
    }
}
